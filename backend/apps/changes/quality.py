"""Data-quality checks (FR-23) and the fixes they suggest (spec section 19).

``scan`` looks at each table's records and reports, in plain words: values missing where
they are usually filled, names entered more than once, the same choice spelled several
ways, numbers, dates and codes that don't fit the rest, links to records that no longer
exist, and records flagged Needs check. Nothing is changed here.

``suggest`` turns the findings that have one clear fix into change proposals for the
Suggestions feed: merge records that are the same thing entered twice (only when none of
their details disagree), and use one spelling for a choice. Missing and
odd values need a person, so the panel links to the records instead.

These checks work from the structure alone (field types, titles, links), never from words
of one kind of business, so they serve any workspace.
"""

from __future__ import annotations

import hashlib
import re
import statistics
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from apps.query.engine import workspace_today
from apps.schema_registry.ssd.models import FieldDef, LogicalType, Table
from apps.storage import flags
from apps.storage.models import BusinessRecord, RecordRelationship
from apps.storage.store import get_record_store

from .models import ChangeProposal

MAX_SCAN = 20_000  # records per table
MAX_IDS = 20
MIN_ROWS = 10


def norm(text: Any) -> str:
    """A name compared without case, punctuation or extra spaces."""
    return " ".join(re.sub(r"[^\w]+", " ", str(text).lower()).split())


def distance(a: str, b: str, limit: int = 2) -> int:
    """Edit distance, stopping early once over ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _stored(table: Table) -> list[FieldDef]:
    """Fields whose values are typed in (not worked out or numbered by the server)."""
    return [
        f
        for f in table.fields
        if not f.computed
        and f.generated is None
        and not (f.rule is not None and f.rule.kind == "fill")
    ]


def _shape(value: str) -> str:
    return re.sub(r"[A-Za-z]", "a", re.sub(r"\d", "9", value.strip()))


def _decimal(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


class _Table:
    """One table's records, read once for every check."""

    def __init__(self, workspace, schema, table: Table):
        self.workspace, self.schema, self.table = workspace, schema, table
        rows = list(
            BusinessRecord.objects.filter(workspace=workspace, table_id=table.id)
            .order_by("created_at")
            .values_list("id", "data")[:MAX_SCAN]
        )
        self.rows = [(str(rid), data or {}) for rid, data in rows]
        self.total = BusinessRecord.objects.filter(workspace=workspace, table_id=table.id).count()
        self.title = next((f for f in table.fields if f.display_role == "title"), None)
        self.links: dict[str, dict[str, str]] = defaultdict(dict)  # record -> field -> target
        rels = {r.id: r for r in schema.ssd.relationships if r.from_table == table.id}
        if rels:
            for rid, rel_id, target in RecordRelationship.objects.filter(
                workspace=workspace, from_table_id=table.id, relationship_id__in=list(rels)
            ).values_list("from_record_id", "relationship_id", "to_record_id"):
                self.links[str(rid)][rels[rel_id].from_field] = str(target)

    def name(self, rid: str, data: dict[str, Any]) -> str:
        """The record's name, else its record number or another identifier."""
        value = data.get(self.title.id) if self.title else None
        if _empty(value):
            value = next(
                (
                    data.get(f.id)
                    for f in self.table.fields
                    if f.unique and f.type == LogicalType.TEXT and not _empty(data.get(f.id))
                ),
                None,
            )
        return str(value) if not _empty(value) else "(no name)"

    def value(self, rid: str, data: dict[str, Any], f: FieldDef) -> Any:
        if f.type == LogicalType.REFERENCE:
            return self.links.get(rid, {}).get(f.id)
        return data.get(f.id)


def _finding(kind: str, text: str, count: int, **extra) -> dict[str, Any]:
    return {"kind": kind, "text": text, "count": count, **extra}


def _records(t: _Table, ids: list[str]) -> list[dict[str, str]]:
    names = {rid: t.name(rid, data) for rid, data in t.rows}
    return [{"id": rid, "title": names.get(rid, "(a record)")} for rid in ids[:MAX_IDS]]


# --- The checks --------------------------------------------------------------------------------


def _missing(t: _Table) -> list[dict[str, Any]]:
    out = []
    n = len(t.rows)
    if not n:
        return out
    for f in _stored(t.table):
        empty = [rid for rid, data in t.rows if _empty(t.value(rid, data, f))]
        filled = n - len(empty)
        if not empty:
            continue
        usual = n >= MIN_ROWS and filled / n >= 0.8
        if not (f.required or usual):
            continue
        why = "though it's required" if f.required else f"though {filled:,} of {n:,} have one"
        out.append(
            _finding(
                "missing",
                f"{len(empty):,} {t.table.label} records have no {f.label}, {why}.",
                len(empty),
                field_id=f.id,
                field=f.label,
                filter={"all": [{"field": f.id, "op": "is_empty"}]},
            )
        )
    return out


def _conflicts(t: _Table, a: tuple[str, dict], b: tuple[str, dict]) -> bool:
    """Do two records disagree on any detail both have?"""
    for f in _stored(t.table):
        if f is t.title:
            continue
        va, vb = t.value(*a, f), t.value(*b, f)
        if _empty(va) or _empty(vb):
            continue
        if norm(va) != norm(vb):
            return True
    return False


def _keep_order(t: _Table, members: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """The record to keep first: the one with the most links to it, then the most details."""
    incoming = Counter(
        str(r)
        for r in RecordRelationship.objects.filter(
            workspace=t.workspace, to_record_id__in=[m[0] for m in members]
        ).values_list("to_record_id", flat=True)
    )
    filled = {m[0]: sum(1 for v in m[1].values() if not _empty(v)) for m in members}
    order = {m[0]: i for i, m in enumerate(members)}  # oldest first
    return sorted(members, key=lambda m: (-incoming[m[0]], -filled[m[0]], order[m[0]]))


def _duplicates(t: _Table) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Findings, and merge proposals for records that are the same thing entered twice."""
    if t.title is None or len(t.rows) < 2:
        return [], []
    groups: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for rid, data in t.rows:
        name = data.get(t.title.id)
        if not _empty(name):
            groups[norm(name)].append((rid, data))
    # Near misses: one letter apart (Chukwuemeka / Chukwuemka), never short names.
    keys = sorted(groups)
    if len(keys) <= 5000:
        by_start: dict[str, list[str]] = defaultdict(list)
        for k in keys:
            by_start[k[:1]].append(k)
        merged_into: dict[str, str] = {}
        for bucket in by_start.values():
            for i, a in enumerate(bucket):
                if a in merged_into or len(a) < 6:
                    continue
                for b in bucket[i + 1 :]:
                    if b in merged_into or len(b) < 6:
                        continue
                    if distance(a, b, 1) <= 1 and not any(
                        _conflicts(t, x, y) for x in groups[a] for y in groups[b]
                    ):
                        merged_into[b] = a
        for b, a in merged_into.items():
            groups[a].extend(groups.pop(b))

    findings, proposals = [], []
    clashing: list[str] = []
    for members in groups.values():
        if len(members) < 2:
            continue
        pairs_agree = all(not _conflicts(t, members[0], other) for other in members[1:]) and all(
            not _conflicts(t, x, y) for x in members for y in members if x is not y
        )
        if not pairs_agree:
            clashing.extend(m[0] for m in members)
            continue
        ordered = _keep_order(t, members)
        keep, rest = ordered[0], ordered[1:]
        values = {}
        for f in _stored(t.table):
            if f.type == LogicalType.REFERENCE or not _empty(keep[1].get(f.id)):
                continue
            found = next((m[1].get(f.id) for m in rest if not _empty(m[1].get(f.id))), None)
            if found is not None:
                values[f.id] = found
        names = sorted({t.name(*m) for m in members})
        proposals.append(
            {
                "kind": "data_fix",
                "source": "detector:duplicates",
                "title": f"Merge {' and '.join(names[:3])} in {t.table.label}",
                "explanation": (
                    f"These {t.table.label} records have the same name"
                    + (" give or take a letter" if len(names) > 1 else "")
                    + " and none of their details disagree, so they look like one "
                    "record entered more than once. Merging keeps one, moves everything "
                    "linked to the others onto it, and removes the others."
                ),
                "evidence": [f"{len(members)} records are named {' / '.join(names[:3])}."],
                "operations": [
                    {
                        "op": "merge_records",
                        "table": t.table.id,
                        "keep": keep[0],
                        "merge": [m[0] for m in rest],
                        "values": values,
                    }
                ],
                "dedupe_key": "merge:" + ":".join(sorted(m[0] for m in members)),
            }
        )
    if proposals:
        count = sum(len(p["operations"][0]["merge"]) + 1 for p in proposals)
        findings.append(
            _finding(
                "duplicates",
                f"{count:,} {t.table.label} records look like the same thing entered twice.",
                count,
                records=_records(t, [p["operations"][0]["keep"] for p in proposals]),
                dedupe_keys=[p["dedupe_key"] for p in proposals],
            )
        )
    if clashing:
        findings.append(
            _finding(
                "repeated_names",
                f"{len(clashing):,} {t.table.label} records share a name with another record "
                "but have different details. They may be different, or one may be out of date.",
                len(clashing),
                records=_records(t, clashing),
            )
        )
    return findings, proposals


def _spellings(t: _Table) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A text field used like a list of choices, with one choice spelled several ways."""
    findings, proposals = [], []
    if len(t.rows) < MIN_ROWS:
        return findings, proposals
    for f in _stored(t.table):
        if f.type != LogicalType.TEXT or f is t.title or f.unique:
            continue
        values = [(rid, data.get(f.id)) for rid, data in t.rows if not _empty(data.get(f.id))]
        raw = Counter(str(v) for _rid, v in values)
        if len(values) < MIN_ROWS or len(raw) > 50 or len(raw) * 3 > len(values):
            continue  # not used like a short list
        spellings: dict[str, Counter] = defaultdict(Counter)
        for text, n in raw.items():
            spellings[norm(text)][text] += n
        variants = {k: c for k, c in spellings.items() if len(c) > 1 and k}
        if not variants:
            continue
        changes = []
        lines = []
        for c in variants.values():
            best = max(c, key=lambda s: (c[s], s[:1].isupper(), -len(s.strip())))
            others = [s for s in c if s != best]
            lines.append(f"{best} is also written {', '.join(repr(o) for o in others)}.")
            for rid, v in values:
                if str(v) in others:
                    changes.append({"record": rid, "field": f.id, "before": v, "after": best})
        if not changes or len(changes) > 1000:
            continue
        digest = hashlib.sha256(
            repr(sorted((k, sorted(c)) for k, c in variants.items())).encode()
        ).hexdigest()[:12]
        key = f"spelling:{t.table.id}:{f.id}:{digest}"
        proposals.append(
            {
                "kind": "data_fix",
                "source": "detector:spellings",
                "title": f"Use one spelling for each {f.label} in {t.table.label}",
                "explanation": (
                    f"{f.label} holds a short list of values, and some are spelled more than "
                    "one way, so reports count them as different. This uses the most common "
                    "spelling for each."
                ),
                "evidence": lines[:5],
                "operations": [{"op": "set_values", "table": t.table.id, "changes": changes}],
                "dedupe_key": key,
            }
        )
        findings.append(
            _finding(
                "spellings",
                f"{len(changes):,} {t.table.label} records spell a {f.label} differently "
                "from the rest.",
                len(changes),
                field_id=f.id,
                field=f.label,
                dedupe_keys=[key],
            )
        )
    return findings, proposals


def _odd(t: _Table, today: date) -> list[dict[str, Any]]:
    out = []
    for f in _stored(t.table):
        values = [(rid, t.value(rid, data, f)) for rid, data in t.rows]
        values = [(rid, v) for rid, v in values if not _empty(v)]
        odd: list[str] = []
        why = ""
        if f.type in (LogicalType.INTEGER, LogicalType.DECIMAL) and len(values) >= 20:
            nums = [(rid, _decimal(v)) for rid, v in values]
            nums = [(rid, n) for rid, n in nums if n is not None]
            only = sorted(n for _rid, n in nums)
            q1, _q2, q3 = statistics.quantiles(only, n=4)
            spread = q3 - q1
            if spread > 0:
                high = q3 + 10 * spread
                odd = [rid for rid, n in nums if n > high]
                why = "far bigger than the rest"
            negatives = [rid for rid, n in nums if n < 0]
            if negatives and len(negatives) <= len(nums) * 0.05:
                odd += negatives
                why = why + " or below zero" if why else "below zero"
        elif f.type in (LogicalType.DATE, LogicalType.DATETIME):
            late = today + timedelta(days=366)
            for rid, v in values:
                try:
                    d = date.fromisoformat(str(v)[:10])
                except ValueError:
                    continue
                if d > late or d.year < 1990:
                    odd.append(rid)
            why = "more than a year ahead or before 1990"
        elif f.type == LogicalType.TEXT and f is not t.title and len(values) >= 20:
            shapes = Counter(_shape(str(v)) for _rid, v in values)
            shape, n = shapes.most_common(1)[0]
            if "9" in shape and n / len(values) >= 0.9 and n < len(values):
                odd = [rid for rid, v in values if _shape(str(v)) != shape]
                example = next(str(v) for _rid, v in values if _shape(str(v)) == shape)
                why = f"not written like the others (such as {example})"
        if odd:
            out.append(
                _finding(
                    "odd_values",
                    f"{len(odd):,} {t.table.label} records have a {f.label} {why}.",
                    len(odd),
                    field_id=f.id,
                    field=f.label,
                    records=_records(t, odd),
                )
            )
    return out


# --- Putting it together -----------------------------------------------------------------------


def _check_tables(workspace, allowed: frozenset[str] | None = None):
    store = get_record_store(workspace)
    schema = store.schema
    today = workspace_today(workspace)
    flagged = flags.flag_counts(workspace)
    for table in schema.ssd.tables:
        if allowed is not None and table.id not in allowed:
            continue
        t = _Table(workspace, schema, table)
        findings: list[dict[str, Any]] = []
        proposals: list[dict[str, Any]] = []
        for check in (_duplicates, _spellings):
            f, p = check(t)
            findings += f
            proposals += p
        findings += _missing(t)
        findings += _odd(t, today)
        if flagged.get(table.id):
            n = flagged[table.id]
            findings.append(
                _finding(
                    "needs_check",
                    f"{n:,} {table.label} records are marked Needs check from the import.",
                    n,
                    needs_check=True,
                )
            )
        yield table, t, findings, proposals


def scan(workspace, allowed: frozenset[str] | None = None) -> dict[str, Any]:
    """The data-quality panel: every table, with its findings (nothing is changed)."""
    open_keys = dict(
        ChangeProposal.objects.filter(workspace=workspace, status__in=ChangeProposal.OPEN)
        .exclude(dedupe_key="")
        .values_list("dedupe_key", "id")
    )
    tables = []
    for table, t, findings, _proposals in _check_tables(workspace, allowed):
        for f in findings:
            keys = f.pop("dedupe_keys", [])
            f["proposals"] = [str(open_keys[k]) for k in keys if k in open_keys]
        tables.append(
            {
                "id": table.id,
                "key": table.key,
                "label": table.label,
                "records": t.total,
                "checked": len(t.rows),
                "findings": findings,
            }
        )
    return {"tables": tables}


def suggest(workspace) -> list[ChangeProposal]:
    """Make change proposals for the findings with one clear fix. Returns the new ones."""
    from .engine import propose
    from .operations import ChangeError

    made = []
    for _table, _t, _findings, proposals in _check_tables(workspace):
        for p in proposals:
            try:
                proposal = propose(workspace, **p)
            except ChangeError:
                continue
            if proposal is not None:
                made.append(proposal)
    return made
