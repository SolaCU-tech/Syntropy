"""Better arrangements as the data grows (spec section 19, Phase 6 step 4).

Each night, and when the owner asks, Syntropy looks at how each table is really used and
suggests a tidier structure, as change proposals the owner approves or declines:

* a text field used like a short list becomes a list of choices;
* a text field holding the names of another table's records becomes a link to them;
* "Label: value" written again and again in a notes field becomes a field of its own;
* counts written in words ("5 ripe 5 unripe", "2 large, 1 small") become number fields, one
  for each word that keeps coming back;
* a text or choice field that is the same on every record linking to the same record (a
  customer's area typed on each sale) moves to that record (Phase 7 restructuring).

These work from the structure and the values alone, never from words of one kind of
business. What fixed rules miss in notes is left to the AI (``ai_ideas``), which sees only
the table and field names and the phrases that recur in the notes with their counts (a
column profile, as at setup), never whole records. Every idea it gives is checked against
the records before it becomes a suggestion.

Repeated names that should be their own table are split at design time (ADR-35); after
that the data-quality panel shows them as a finding.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.utils import timezone
from pydantic import BaseModel, Field

from apps.schema_registry.ssd.models import LogicalType
from apps.schema_registry.ssd.naming import make_machine_key
from apps.storage.store import get_record_store

from .models import ChangeProposal
from .quality import _decimal, _empty, _stored, _Table, norm

logger = logging.getLogger("syntropy.changes")

MIN_FILLED = 20  # values a field needs before its use says anything
MAX_CHOICES = 12
MIN_PER_CHOICE = 2
MIN_PER_KIND = 5  # records per choice, on average
MAX_CHOICE_LENGTH = 40
LINK_SHARE = 0.8  # share of values that must already be names in the other table
MAX_CREATE = 200
NOTES_MIN_LENGTH = 25  # average length that makes a text field a notes field
AI_EVERY = timedelta(days=7)
MAX_PHRASES = 40
MIN_COUNTS = 3  # values a counted word needs (the pattern is narrow, so few are enough)
MAX_COUNT_FIELDS = 4


def _digest(items: Any) -> str:
    return hashlib.sha256(repr(items).encode()).hexdigest()[:12]


def _plural_one(label: str) -> str:
    from .operations import _one

    return _one(label)


def _text_fields(t: _Table) -> list:
    return [
        f
        for f in _stored(t.table)
        if f.type == LogicalType.TEXT and f is not t.title and not f.unique
    ]


def _values(t: _Table, field_id: str) -> list[tuple[str, str]]:
    return [
        (rid, str(data[field_id]))
        for rid, data in t.rows
        if not _empty(data.get(field_id)) and isinstance(data.get(field_id), str)
    ]


def _threshold(n: int) -> int:
    return max(5, -(-n // 10))  # at least 5, and at least one in ten


# --- Text -> link -------------------------------------------------------------------------------


def _names(t: _Table) -> dict[str, str]:
    """A table's record names compared loosely -> record ID (names used once only)."""
    if t.title is None:
        return {}
    seen: dict[str, str] = {}
    repeated: set[str] = set()
    for rid, data in t.rows:
        value = data.get(t.title.id)
        if _empty(value):
            continue
        key = norm(value)
        if key in seen:
            repeated.add(key)
        seen[key] = rid
    return {k: v for k, v in seen.items() if k not in repeated}


def _link_ideas(t: _Table, others: list[_Table], linked: set[str], used: set[str]):
    out = []
    for f in _text_fields(t):
        values = _values(t, f.id)
        if len(values) < MIN_FILLED // 2:
            continue
        distinct = {norm(v) for _rid, v in values} - {""}
        if len(distinct) < 2:
            continue
        best = None
        for other in others:
            if other.table.id == t.table.id or other.table.id in linked or other.title is None:
                continue
            index = _names(other)
            if len(index) < 2:
                continue
            hits = sum(1 for _rid, v in values if norm(v) in index)
            share = hits / len(values)
            if share >= LINK_SHARE and (best is None or share > best[1]):
                best = (other, share, index)
        if best is None:
            continue
        other, share, index = best
        missing = sorted({norm(v): v for _rid, v in values if norm(v) not in index}.items())
        required = [
            g
            for g in other.table.fields
            if g.required and g is not other.title and not g.computed and g.generated is None
        ]
        if missing and (required or len(missing) > MAX_CREATE):
            continue  # names can't be added without details only the owner knows
        create = [{"id": str(uuid4()), "name": text.strip()} for _k, text in missing]
        target = other.table.label
        examples = sorted({v.strip() for _rid, v in values if norm(v) in index})[:3]
        explanation = (
            f"{f.label} in {t.table.label} holds the names of {target} records "
            f"({share:.0%} of them match). As a link, each {_plural_one(t.table.label)} opens "
            f"its {_plural_one(target)}, reports can use the {_plural_one(target)}'s details, "
            "and a name can't be mistyped."
        )
        out.append(
            {
                "kind": "structure",
                "source": "detector:link",
                "title": f"Link {f.label} in {t.table.label} to {target}",
                "explanation": explanation,
                "evidence": [f"For example {', '.join(examples)}."]
                + (
                    [f"{len(create)} names aren't in {target} yet and would be added."]
                    if create
                    else []
                ),
                "operations": [
                    {
                        "op": "convert_to_link",
                        "table": t.table.id,
                        "field": f.id,
                        "to_table": other.table.id,
                        "create": create,
                    }
                ],
                "dedupe_key": f"link:{t.table.id}:{f.id}:{other.table.id}",
            }
        )
        used.add(f.id)
    return out


# --- Fields that describe the linked record -> move there --------------------------------------

MOVE_MIN_GROUPS = 3  # linked records with two or more records each, all agreeing


def _move_ideas(t: _Table, tables: dict[str, _Table], used: set[str]):
    out = []
    rels = [
        r
        for r in t.schema.ssd.relationships
        if r.from_table == t.table.id and (r.cardinality or "many_to_one") == "many_to_one"
    ]
    for rel in rels:
        target = tables.get(rel.to_table)
        if target is None:
            continue
        taken = {g.label.strip().lower() for g in target.table.fields}
        fields = []
        evidence = []
        for f in t.table.fields:
            if (
                f.id in used
                or f.type not in (LogicalType.TEXT, LogicalType.ENUM)
                or f.display_role == "title"
                or f.unique
                or f.computed
                or f.label.strip().lower() in taken
            ):
                continue
            groups: dict[str, set[str]] = defaultdict(set)
            sizes: Counter = Counter()
            unlinked = 0
            for rid, data in t.rows:
                value = data.get(f.id)
                if _empty(value):
                    continue
                to = t.links.get(rid, {}).get(rel.from_field)
                if to is None:
                    unlinked += 1
                    continue
                groups[to].add(norm(value))
                sizes[to] += 1
            filled = sum(sizes.values())
            if unlinked or filled < MIN_FILLED // 2:
                continue
            if any(len(v) > 1 for v in groups.values()):
                continue
            shared = sum(1 for k, n in sizes.items() if n >= 2)
            distinct = {next(iter(v)) for v in groups.values()}
            if shared < MOVE_MIN_GROUPS or len(distinct) < 2:
                continue
            fields.append(f)
            evidence.append(
                f"{f.label} is the same on every {t.table.label} record of the same "
                f"{_plural_one(target.table.label)} ({len(groups)} "
                f"{target.table.label.lower()}, {filled} records)."
            )
        if not fields:
            continue
        names = ", ".join(f.label for f in fields)
        one = _plural_one(target.table.label)
        out.append(
            {
                "kind": "structure",
                "source": "detector:move",
                "title": f"Move {names} from {t.table.label} to {target.table.label}",
                "explanation": (
                    f"{names} describe{'s' if len(fields) == 1 else ''} the {one}, not each "
                    f"{_plural_one(t.table.label)}: it never differs between records of the "
                    f"same {one}. Kept on {target.table.label}, it is typed once and can't "
                    "drift apart."
                ),
                "evidence": evidence,
                "operations": [
                    {
                        "op": "move_fields",
                        "table": t.table.id,
                        "fields": [f.id for f in fields],
                        "via": rel.from_field,
                    }
                ],
                "dedupe_key": f"move:{t.table.id}:{rel.from_field}:"
                + ":".join(sorted(f.id for f in fields)),
            }
        )
        used.update(f.id for f in fields)
    return out


# --- Text -> choices ----------------------------------------------------------------------------


def _choice_ideas(t: _Table, used: set[str]):
    out = []
    for f in _text_fields(t):
        if f.id in used:
            continue
        values = _values(t, f.id)
        if len(values) < MIN_FILLED:
            continue
        spellings: dict[str, Counter] = defaultdict(Counter)
        for _rid, v in values:
            spellings[norm(v)][v.strip()] += 1
        spellings.pop("", None)
        k = len(spellings)
        if not 2 <= k <= MAX_CHOICES or len(values) < k * MIN_PER_KIND:
            continue
        if any(sum(c.values()) < MIN_PER_CHOICE for c in spellings.values()):
            continue
        if any(len(s) > MAX_CHOICE_LENGTH for c in spellings.values() for s in c):
            continue
        if sum(1 for _rid, v in values if _decimal(v) is not None) * 2 > len(values):
            continue  # numbers typed as text are not a list of choices
        ranked = sorted(spellings.items(), key=lambda kv: -sum(kv[1].values()))
        taken: set[str] = set()
        options, mapping = [], {}
        for key, c in ranked:
            label = max(c, key=lambda s: (c[s], s[:1].isupper(), -len(s)))
            option_key = make_machine_key(label, taken)
            taken.add(option_key)
            options.append({"key": option_key, "label": label})
            mapping[key] = option_key
        counts = ", ".join(
            f"{o['label']} ({sum(c.values())})" for o, (_k, c) in zip(options, ranked, strict=True)
        )
        out.append(
            {
                "kind": "structure",
                "source": "detector:choices",
                "title": f"Make {f.label} in {t.table.label} a list of choices",
                "explanation": (
                    f"{len(values):,} {t.table.label} records use only {k} different "
                    f"{f.label} values. As a list, people pick instead of typing, so values "
                    "stay the same and reports group them correctly."
                ),
                "evidence": [f"Values used: {counts}."],
                "operations": [
                    {
                        "op": "convert_to_choice",
                        "table": t.table.id,
                        "field": f.id,
                        "options": options,
                        "mapping": mapping,
                    }
                ],
                "dedupe_key": f"choices:{t.table.id}:{f.id}:{_digest(sorted(mapping))}",
            }
        )
    return out


# --- Notes -> fields ----------------------------------------------------------------------------

LABELLED = re.compile(r"(?:^|[\n;,.]\s*)([A-Za-z][A-Za-z ]{1,24}?)\s*:\s*([^\n;,]{1,40})")
NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def _notes_fields(t: _Table) -> list:
    out = []
    for f in _text_fields(t):
        values = _values(t, f.id)
        if len(values) >= MIN_FILLED // 2 and (
            sum(len(v) for _rid, v in values) / len(values) >= NOTES_MIN_LENGTH
        ):
            out.append((f, values))
    return out


def _field_type(values: list[str]) -> tuple[str, list[Any]]:
    numbers = [_decimal(v.replace(",", "")) for v in values]
    if all(n is not None and n.is_finite() for n in numbers):
        return "decimal", [_number(n) for n in numbers]
    return "text", [v[:200] for v in values]


def _number(n: Decimal) -> str:
    from .operations import DECIMAL_SCALE

    return (
        str(round(n, DECIMAL_SCALE).normalize())
        if n.as_tuple().exponent < -DECIMAL_SCALE
        else str(n)
    )


def _taken_labels(t: _Table) -> set[str]:
    return {norm(f.label) for f in t.table.fields}


def _new_field(
    t: _Table,
    notes,
    *,
    label: str,
    type_: str,
    fill: dict[str, Any],
    source: str,
    why: str,
    key: str,
) -> dict[str, Any]:
    return {
        "kind": "structure",
        "source": source,
        "title": f"Add a {label} field to {t.table.label}",
        "explanation": why,
        "evidence": [f"{len(fill):,} {t.table.label} records mention it in {notes.label}."],
        "operations": [
            {
                "op": "add_field",
                "table": t.table.id,
                "field": {"label": label, "type": type_},
                "fill": fill,
            }
        ],
        "dedupe_key": key,
    }


def _notes_ideas(t: _Table):
    out = []
    taken = _taken_labels(t)
    for f, values in _notes_fields(t):
        found: dict[str, dict[str, str]] = defaultdict(dict)  # label -> record -> value
        spelled: dict[str, Counter] = defaultdict(Counter)
        for rid, text in values:
            for label, value in LABELLED.findall(text):
                key = norm(label)
                if key and rid not in found[key]:
                    found[key][rid] = value.strip()
                    spelled[key][label.strip()] += 1
        need = _threshold(len(values))
        for key, by_record in sorted(found.items(), key=lambda kv: -len(kv[1]))[:3]:
            if len(by_record) < need or key in taken:
                continue
            label = spelled[key].most_common(1)[0][0]
            label = label[:1].upper() + label[1:]
            type_, cast = _field_type(list(by_record.values()))
            fill = dict(zip(by_record, cast, strict=True))
            out.append(
                _new_field(
                    t,
                    f,
                    label=label,
                    type_=type_,
                    fill=fill,
                    source="detector:notes",
                    why=(
                        f'{f.label} often says "{label}: …". As its own field, {label} '
                        "can be filled in on the form, filtered and used in reports. The "
                        "notes stay as they are."
                    ),
                    key=f"notes:{t.table.id}:{f.id}:{key}",
                )
            )
    return out


# --- Counts written in text --------------------------------------------------------------------

COUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:x\s+)?([A-Za-z][A-Za-z-]{1,24})")
COUNT_GLUE = re.compile(r"^(?:\s|,|&|\+|/|;|\band\b)*$", re.IGNORECASE)


def _counts(text: str) -> dict[str, Decimal] | None:
    """{word: number} when the whole text is counts of things ("5 ripe 5 unripe", "2 large,
    1 small"), else None. A word written twice is never guessed at."""
    found: dict[str, Decimal] = {}
    end = 0
    for m in COUNT.finditer(text):
        if not COUNT_GLUE.match(text[end : m.start()]):
            return None
        word = m.group(2).casefold()
        if word in found:
            return None
        found[word] = Decimal(m.group(1))
        end = m.end()
    if not found or not COUNT_GLUE.match(text[end:]):
        return None
    return found


def _count_ideas(t: _Table):
    """A text field where some values are only counts of a few kinds of thing: one number
    field per kind that keeps coming back, filled from those values. The text stays as it is,
    and values that aren't counts ("all ripe") are left for the owner."""
    out = []
    taken = _taken_labels(t)
    for f in _text_fields(t):
        values = _values(t, f.id)
        if len(values) < MIN_FILLED // 2:
            continue
        by_word: dict[str, dict[str, Decimal]] = defaultdict(dict)
        spelled: dict[str, Counter] = defaultdict(Counter)
        for rid, text in values:
            counts = _counts(text)
            for word, n in (counts or {}).items():
                by_word[word][rid] = n
            for m in COUNT.finditer(text) if counts else []:
                spelled[m.group(2).casefold()][m.group(2)] += 1
        words = [
            w
            for w, found in sorted(by_word.items(), key=lambda kv: -len(kv[1]))
            if len(found) >= MIN_COUNTS and norm(w) not in taken
        ][:MAX_COUNT_FIELDS]
        if not words:
            continue
        operations, labels = [], []
        for word in words:
            label = spelled[word].most_common(1)[0][0]
            label = label[:1].upper() + label[1:]
            numbers = by_word[word]
            whole = all(n == n.to_integral_value() for n in numbers.values())
            operations.append(
                {
                    "op": "add_field",
                    "table": t.table.id,
                    "field": {"label": label, "type": "integer" if whole else "decimal"},
                    "fill": {rid: int(n) if whole else _number(n) for rid, n in numbers.items()},
                }
            )
            labels.append(label)
        shown = " and ".join(labels) if len(labels) <= 2 else ", ".join(labels)
        records = len({rid for w in words for rid in by_word[w]})
        example = next(text for rid, text in values if _counts(text))
        out.append(
            {
                "kind": "structure",
                "source": "detector:counts",
                "title": f"Count {shown} in {t.table.label} as numbers",
                "explanation": (
                    f'{f.label} sometimes holds counts written in words, like "{example}". '
                    f"As number fields, {shown} can be added up, filtered and used in "
                    f"reports. {f.label} stays as it is, and records that don't give a count "
                    "are left empty for you to fill in."
                ),
                "evidence": [f"{records:,} {t.table.label} records give counts in {f.label}."],
                "operations": operations,
                "dedupe_key": f"counts:{t.table.id}:{f.id}:{':'.join(words)}",
            }
        )
    return out


# --- AI ideas for notes -------------------------------------------------------------------------

STOP = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
        "not",
        "no",
        "yes",
    }
)
SYSTEM = (
    "You help a small-business owner keep their records tidy. You get the tables of their "
    "workspace with their fields, and, for some notes fields, phrases that recur in the "
    "notes with how many records use them. Suggest at most 3 new fields that would capture "
    "something people keep writing in the notes, so it can be filled in, filtered and "
    "counted. Only use a phrase from the list, exactly as written. kind is yes_no when the "
    "phrase being there means yes, number when a number written next to the phrase is the "
    "value. Never suggest a field the table already has. Return no ideas if none is clearly "
    "useful."
)


class Idea(BaseModel):
    table: str = Field(max_length=120)
    notes_field: str = Field(max_length=120)
    phrase: str = Field(max_length=80)
    field_label: str = Field(max_length=60)
    kind: str = Field(max_length=10)
    why: str = Field(max_length=300)


class Ideas(BaseModel):
    ideas: list[Idea] = Field(default_factory=list, max_length=3)


def _phrases(values: list[tuple[str, str]]) -> Counter:
    """Words and two- or three-word phrases, counted once per record."""
    counts: Counter = Counter()
    for _rid, text in values:
        words = re.findall(r"[a-z]+", text.lower())
        grams = set()
        for n in (1, 2, 3):
            for i in range(len(words) - n + 1):
                gram = words[i : i + n]
                if gram[0] in STOP or gram[-1] in STOP or len("".join(gram)) < 4:
                    continue
                grams.add(" ".join(gram))
        counts.update(grams)
    return counts


def _profile(tables: list[_Table]) -> tuple[dict[str, Any], dict[tuple[str, str], Any]]:
    prompt: dict[str, Any] = {"tables": []}
    notes: dict[tuple[str, str], Any] = {}
    for t in tables:
        entry: dict[str, Any] = {
            "table": t.table.label,
            "fields": [f.label for f in t.table.fields],
        }
        for f, values in _notes_fields(t):
            need = _threshold(len(values))
            common = [(p, n) for p, n in _phrases(values).most_common(MAX_PHRASES) if n >= need]
            if common:
                entry.setdefault("notes", []).append(
                    {
                        "field": f.label,
                        "records_with_notes": len(values),
                        "phrases": [{"phrase": p, "records": n} for p, n in common],
                    }
                )
                notes[(t.table.label, f.label)] = (t, f, values)
        prompt["tables"].append(entry)
    return prompt, notes


def _ran_lately(workspace) -> bool:
    from apps.ai.models import AIUsage

    return AIUsage.objects.filter(
        workspace=workspace, purpose="arrange", created_at__gte=timezone.now() - AI_EVERY
    ).exists()


def ai_ideas(workspace, tables: list[_Table]) -> list[dict[str, Any]]:
    """Ask the AI which recurring note phrases deserve a field; check each on the records."""
    from apps.ai.client import UsageSink, ask_json
    from apps.ai.providers import JsonRequest, ProviderError

    if not settings.ARRANGE_AI or _ran_lately(workspace):
        return []
    prompt, notes = _profile(tables)
    if not notes:
        return []
    request = JsonRequest(
        purpose="arrange",
        system=SYSTEM,
        prompt=json.dumps(prompt),
        schema=Ideas.model_json_schema(),
        max_output_tokens=4096,
        temperature=0.0,
    )
    try:
        answer = ask_json(request, Ideas, UsageSink(workspace=workspace))
    except ProviderError as exc:
        logger.info("Arrangement ideas skipped", extra={"error_code": exc.code})
        return []
    out = []
    for idea in answer.ideas:
        found = notes.get((idea.table, idea.notes_field))
        if found is None:
            continue
        t, f, values = found
        label = idea.field_label.strip()
        if not label or norm(label) in _taken_labels(t):
            continue
        phrase = norm(idea.phrase)
        fill: dict[str, Any] = {}
        if idea.kind == "number":
            near = re.compile(
                rf"(-?\d+(?:\.\d+)?)\s*(?:\w+\s+){{0,2}}{re.escape(phrase)}"
                rf"|{re.escape(phrase)}\s*(?:\w+\s+){{0,2}}?[:=]?\s*(-?\d+(?:\.\d+)?)"
            )
            for rid, text in values:
                m = near.search(" ".join(re.findall(r"[a-z]+|-?\d+(?:\.\d+)?", text.lower())))
                if m:
                    fill[rid] = _number(Decimal(m.group(1) or m.group(2)))
            type_ = "decimal"
        elif idea.kind == "yes_no":
            fill = {rid: True for rid, text in values if phrase and phrase in norm(text)}
            type_ = "boolean"
        else:
            continue
        if len(fill) < _threshold(len(values)):
            continue  # the records don't bear it out
        out.append(
            _new_field(
                t,
                f,
                label=label[:60],
                type_=type_,
                fill=fill,
                source="ai:notes",
                why=idea.why.strip() + " The notes stay as they are.",
                key=f"ai-notes:{t.table.id}:{f.id}:{norm(label)}",
            )
        )
    return out


# --- Putting it together ------------------------------------------------------------------------


def ideas(workspace, *, ai: bool = False) -> list[dict[str, Any]]:
    """Every arrangement suggestion that fits the data now, as proposal arguments."""
    schema = get_record_store(workspace).schema
    tables = [_Table(workspace, schema, table) for table in schema.ssd.tables]
    linked: dict[str, set[str]] = defaultdict(set)
    for rel in schema.ssd.relationships:
        linked[rel.from_table].add(rel.to_table)
    by_id = {t.table.id: t for t in tables}
    out: list[dict[str, Any]] = []
    for t in tables:
        used: set[str] = set()
        out += _link_ideas(t, tables, linked[t.table.id], used)
        out += _move_ideas(t, by_id, used)
        out += _choice_ideas(t, used)
        out += _notes_ideas(t)
        out += _count_ideas(t)
    if ai:
        out += ai_ideas(workspace, tables)
    return out


def suggest(workspace, *, ai: bool = False) -> list[ChangeProposal]:
    """Add the arrangement suggestions to the feed. Returns the new proposals."""
    from .engine import propose
    from .operations import ChangeError

    made = []
    for p in ideas(workspace, ai=ai):
        try:
            proposal = propose(workspace, **p)
        except ChangeError as exc:
            logger.info("Arrangement idea dropped", extra={"reason": str(exc)})
            continue
        if proposal is not None:
            made.append(proposal)
    return made
