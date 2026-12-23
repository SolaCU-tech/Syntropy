"""The checks a golden run makes, in the order an owner meets them.

Each check adds a plain-words problem to the result when Syntropy's answer differs from the
spreadsheet's. Checks keep going after a problem so a single run lists every difference.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from dataclasses import field as dc_field
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from unittest import mock

from apps.ai.providers import FakeProvider, override_provider
from apps.storage.models import RecordOrigin

from .harness import INFO_KINDS, _decimal, _text, same_value

if TYPE_CHECKING:
    from .harness import Run

MAX_VALUE_PROBLEMS = 25  # per field, so one broken rule doesn't drown the rest
# Answers can bring up new questions; an owner answers those too, round after round.
MAX_REVIEW_ROUNDS = 4


def run_checks(run: Run) -> None:
    job = run.generate()
    r = run.result
    r.notes.extend(run.case.expected.get("known_gaps", []))
    if not r.check(
        job["status"] == "ready",
        f"The design didn't finish: status {job['status']!r} ({job.get('error') or job})",
    ):
        return
    review(run)
    if any(p.startswith("The review still blocks") for p in r.problems):
        return  # the problems list what is still open; the design is saved with them
    activate(run)
    if r.problems and any(p.startswith("Activation") for p in r.problems):
        return
    with (
        mock.patch("apps.query.engine.workspace_today", lambda ws: run.case.today),
        mock.patch("apps.reports.services.workspace_today", lambda ws: run.case.today),
    ):
        Workspace(run).check_all()


# --- Matching a different design ------------------------------------------------------------


@dataclass
class DesignMap:
    """How the design expected.json was written against (the case's recorded proposal) maps
    onto the design the run actually built. A live design names tables and fields its own way
    ("Freight Waybills" for "Waybills"), so they are matched by the sheet and column they are
    read from, never by their names. Labels are compared with ``_text``. A field can have
    several candidates: a sheet split in two (ADR-35) puts its columns on both tables."""

    tables: dict[str, str] = dc_field(default_factory=dict)  # expected table -> actual
    fields: dict[tuple[str, str], list[str]] = dc_field(default_factory=dict)

    def table(self, label: str) -> str:
        return self.tables.get(_text(label), label)

    def field(self, table: str, label: str) -> str:
        return self.field_options(table, label)[0]

    def field_options(self, table: str, label: str) -> list[str]:
        return self.fields.get((_text(table), _text(label))) or [label]


def design_map(reference: dict[str, Any], actual: dict[str, Any]) -> DesignMap:
    out = DesignMap()
    actual_tables = actual.get("tables", [])
    for ref in reference.get("tables", []):
        sheet = _text(ref.get("source_sheet") or "")
        if not sheet:
            continue
        same_sheet = [t for t in actual_tables if _text(t.get("source_sheet") or "") == sheet]
        if not same_sheet:
            continue
        # Several tables can read one sheet (receipts and their items): the same way of
        # reading it wins, then the same name.
        same_sheet.sort(
            key=lambda t: (
                t.get("one_record_per", "row") != ref.get("one_record_per", "row"),
                _text(t.get("label", "")) != _text(ref.get("label", "")),
            )
        )
        out.tables[_text(ref["label"])] = same_sheet[0]["label"]
        for f in ref.get("fields", []):
            column = _text(f.get("source_column") or "")
            found = [
                g["label"]
                for t in same_sheet
                for g in t.get("fields", [])
                if column
                and _text(g.get("source_column") or "") == column
                # Numbers counted in one column's words are told apart by the word.
                and _text(g.get("count_word") or "") == _text(f.get("count_word") or "")
            ]
            if found:
                out.fields[(_text(ref["label"]), _text(f["label"]))] = found
    return out


def actual_design(run: Run) -> DesignMap:
    """The map from the case's recorded design to the one this run built."""
    from apps.ingestion.models import GenerationJob

    job = GenerationJob.objects.filter(workspace_id=run.ws).latest("created_at")
    return design_map(run.case.reference or run.case.proposal, job.proposal or {})


# --- Review --------------------------------------------------------------------------------


def _item_place(item, labels: dict[str, str], fields: dict[str, tuple[str, str]]) -> tuple:
    payload = item.payload or {}
    table = labels.get(item.table_id) or payload.get("table") or ""
    field = ""
    if item.field_id in fields:
        table, field = fields[item.field_id]
    elif payload.get("field"):
        field = payload["field"]
    return table or "", field or ""


def review(run: Run) -> None:
    """Every question the review asks must be one the case expects; every expected one must
    be asked. Then answer them as the case says (or with the first choice) and go on. An
    answer can bring up a new question (a skipped row leaves a link with nothing to point
    at), so it goes round again, as an owner would, until none is left."""
    from apps.ingestion.mapping import MUST
    from apps.ingestion.models import GenerationJob
    from apps.schema_registry import registry

    r = run.result
    job = GenerationJob.objects.filter(workspace_id=run.ws).latest("created_at")
    document = registry.to_document(job.draft)
    labels = {t["id"]: t["label"] for t in document["tables"]}
    fields = {f["id"]: (t["label"], f["label"]) for t in document["tables"] for f in t["fields"]}
    names = actual_design(run)
    expected = list(run.case.expected.get("review", {}).get("must", []))
    import os

    if os.environ.get("GOLDEN_DEBUG"):
        for i in job.review_items.filter(current=True).exclude(severity=MUST):
            print("ASSUMED", i.kind, _item_place(i, labels, fields), i.message)
    seen = Counter()
    r.score["questions"] = 0
    r.score["assumptions"] = (
        job.review_items.filter(current=True).exclude(severity=MUST).exclude(kind__in=INFO_KINDS)
    ).count()
    r.score["unexpected_questions"] = 0
    answered: set[str] = set()
    for _round in range(MAX_REVIEW_ROUNDS):
        job.refresh_from_db()
        items = [
            i
            for i in job.review_items.filter(current=True, severity=MUST, status="open")
            if i.kind not in INFO_KINDS and str(i.id) not in answered
        ]
        if not items:
            break
        r.score["questions"] += len(items)
        decisions = _answer(run, items, expected, seen, names, labels, fields)
        answered.update(str(i.id) for i in items)
        if not decisions:
            break
        run.api("post", "review-items/resolve/", {"decisions": decisions})
    r.score["missed_questions"] = sum(
        1 for e in expected if not seen[id(e)] and not e.get("optional")
    )
    for e in expected:
        r.check(
            seen[id(e)] > 0 or e.get("optional"),
            f"Expected review question not asked: [{e['kind']}] {e.get('table')}."
            f"{e.get('field', '')} {e.get('message', '')}".rstrip(),
        )
    review_data = run.api("get", "review/")
    if not r.check(
        review_data["can_activate"], "The review still blocks activation after answering"
    ):
        for i in job.review_items.filter(current=True, severity=MUST, status="open"):
            table, field = _item_place(i, labels, fields)
            r.check(False, f"  still open: [{i.kind}] {table}.{field}: {i.message} {i.choices}")
    for line in review_data.get("reconciliation", []):
        if line.get("kind") == "total" and not line.get("matches", True):
            r.check(False, f"Review reconciliation doesn't match: {line}")


def _answer(run: Run, items, expected, seen, names, labels, fields) -> list[dict[str, Any]]:
    r = run.result
    decisions = []
    for item in items:
        table, field = _item_place(item, labels, fields)
        r.asked.add((_text(table), _text(field)))
        match = next(
            (
                e
                for e in expected
                if e["kind"] == item.kind
                # An optional question with no table is matched by its words alone: a live
                # design may name the table differently, or have tables the recording lacks.
                and (
                    ("table" not in e and e.get("optional") and e.get("message"))
                    or (
                        _text(names.table(e.get("table", ""))) == _text(table)
                        and _text(names.field(e.get("table", ""), e.get("field", "")))
                        == _text(field)
                    )
                )
                and (not e.get("message") or _text(e["message"]) in _text(item.message))
            ),
            None,
        )
        where = f"{table}.{field}" if field else table
        if match is None:
            r.score["unexpected_questions"] += 1
            r.check(
                False,
                f"Unexpected review question [{item.kind}] {where}: {item.message}"
                + (f" (row {item.source_row})" if item.source_row else ""),
            )
            choice = _default_choice(item.choices)
        else:
            seen[id(match)] += 1
            if match.get("optional"):
                # A correct question only some designs raise: never over the baseline.
                r.score["optional_questions"] = r.score.get("optional_questions", 0) + 1
            choice = match.get("choice")
            if choice not in item.choices:
                choice = _default_choice(item.choices)
        if choice:
            decision: dict[str, Any] = {"item": str(item.id), "choice": choice}
            if match and "value" in match:
                decision["value"] = match["value"]
            decisions.append(decision)
    return decisions


def _default_choice(choices: list[str]) -> str | None:
    for c in (
        "keep_typed",
        "keep",
        "accept",
        "use_suggestion",
        "allow_repeats",
        "day_first",
        "add_record",
        "empty",
        "skip_row",
    ):
        if c in choices:
            return c
    safe = [c for c in choices if c not in ("value", "use_option")]
    return safe[0] if safe else None


def activate(run: Run) -> None:
    r = run.result
    run.api("post", "activate/", {}, status=202)
    job = run.api("get", "generation-jobs/")
    r.check(
        job["activation_status"] == "done",
        f"Activation failed: {job.get('activation_error')}",
    )


# --- The live workspace ----------------------------------------------------------------------


class Workspace:
    def __init__(self, run: Run):
        from apps.storage.schema import active_schema
        from apps.storage.store import get_record_store
        from apps.tenancy.models import Workspace as WorkspaceModel

        self.run = run
        self.r = run.result
        self.expected = run.case.expected
        self.workspace = WorkspaceModel.objects.get(pk=run.ws)
        self.store = get_record_store(self.workspace)
        self.schema = active_schema(self.workspace)
        self.ssd = self.schema.ssd
        self.tables = {_text(t.label): t for t in self.ssd.tables}
        self.rel_by_field = {r.from_field: r for r in self.ssd.relationships}
        self._records: dict[str, list] = {}
        self.names = actual_design(run)
        # Actual table ID -> the expected answers' name for it, to find its fields.
        self.expected_name: dict[str, str] = {}

    # Lookups

    def table(self, label: str):
        t = self.tables.get(_text(label)) or self.tables.get(_text(self.names.table(label)))
        if t is None:
            self.r.check(False, f"Table {label!r} is missing from the workspace")
            return None
        self.expected_name.setdefault(t.id, label)
        return t

    def field(self, table, label: str):
        wanted = [label]
        if table.id in self.expected_name:
            wanted += self.names.field_options(self.expected_name[table.id], label)
        for name in wanted:
            for f in table.fields:
                if _text(f.label) == _text(name):
                    return f
        return None

    def records(self, table) -> list:
        if table.id not in self._records:
            rows = list(self.store.queryset(table.id).order_by("created_at", "id"))
            self._records[table.id] = self.store.hydrate(table.id, rows)
        return self._records[table.id]

    def kind(self, f) -> str:
        return str(f.type.value)

    def display(self, f, value: Any) -> Any:
        """A stored value as the owner sees it: choice keys as labels."""
        if f.options and value not in (None, ""):
            by_key = {o.key: o.label for o in f.options}
            return by_key.get(value, value)
        return value

    def titles(self, table) -> dict[str, list[str]]:
        """Each record's text identifiers (title and unique text fields), by record ID."""
        text_fields = [
            f
            for f in table.fields
            if self.kind(f) == "text"
            and (f.unique or (f.display_role and f.display_role.value == "title"))
        ]
        out: dict[str, list[str]] = {}
        for rec in self.records(table):
            out[str(rec.id)] = [
                _text(rec.values.get(f.id)) for f in text_fields if rec.values.get(f.id)
            ]
        return out

    # Checks

    def check_all(self) -> None:
        import os

        if os.environ.get("GOLDEN_DEBUG"):
            print("\n".join(describe_rules(self.ssd)))
        for label, spec in self.expected.get("tables", {}).items():
            table = self.table(label)
            if table is not None:
                self.check_table(table, spec)
        self.check_totals()
        self.check_stock()
        self.check_ask()
        self.check_reports()
        # Last: adding records changes the numbers the checks above compare.
        self.check_new_records()

    def entries_of(self, table):
        """The table holding one record per row of ``table``'s sheet when the rows sharing a
        name were split off (ADR-35), and its link to ``table``; (None, None) otherwise."""
        from apps.ingestion.models import GenerationJob

        plan = GenerationJob.objects.filter(workspace_id=self.run.ws).latest("created_at").plan
        mine = plan.get(table.id) or {}
        for rel in self.ssd.relationships:
            other = plan.get(rel.from_table) or {}
            if (
                rel.to_table == table.id
                and other.get("one_record_per") == "row"
                and mine.get("one_record_per") == "distinct_title"
                and other.get("source_sheet") == mine.get("source_sheet")
                and other.get("source_file") == mine.get("source_file")
            ):
                return self.ssd.table_by_id(rel.from_table), rel
        return None, None

    def check_table(self, table, spec: dict[str, Any]) -> None:
        r = self.r
        expected = spec["records"]
        records = self.records(table)
        entries, link = self.entries_of(table)
        if entries is not None and len(records) != len(expected):
            # One record per name plus one per row (ADR-35): the file's rows are the
            # entries, and what the rows of a name share is read through their link.
            self.expected_name.setdefault(entries.id, self.expected_name.get(table.id, ""))
            self.check_split(table, entries, link, spec)
            return
        r.check(
            len(records) == len(expected),
            f"{table.label}: {len(records)} records, expected {len(expected)}",
        )
        by_key: dict[str, Any] = {}
        if spec["key"] == "#row":
            # No field is unique: find each record by the file row it was imported from.
            key_name = "file row"
            origins = {
                str(o.record_id): o.source_rows
                for o in RecordOrigin.objects.filter(workspace=self.workspace, table_id=table.id)
            }
            for rec in records:
                for n in origins.get(str(rec.id), [])[:1]:
                    by_key[_text(n)] = rec
        else:
            key_field = self.field(table, spec["key"])
            if not r.check(
                key_field is not None, f"{table.label}: key field {spec['key']!r} missing"
            ):
                return
            key_name = key_field.label
            for rec in records:
                k = _text(self.display(key_field, rec.values.get(key_field.id)))
                by_key[k] = rec
        missing = [k for k in expected if _text(k) not in by_key]
        r.check(
            not missing,
            f"{table.label}: {len(missing)} records not found by {key_name}, e.g. {missing[:3]}",
        )
        for label in spec.get("text", []):
            f = self.field(table, spec.get("renamed", {}).get(label, label))
            if f is not None:
                # A link to the records it names keeps the codes too (its values are
                # checked against the linked titles below).
                r.check(
                    self.kind(f) == "text" or f.id in self.rel_by_field,
                    f"{table.label}.{f.label} names things (codes, numbers, phones) but is "
                    f"{self.kind(f)}, not text",
                )
        labels = next(iter(expected.values()), {}).keys()
        renamed = spec.get("renamed", {})
        for label in labels:
            f = self.field(table, renamed.get(label, label))
            if not r.check(f is not None, f"{table.label}: field {label!r} is missing"):
                continue
            self.check_field(table, f, {k: v.get(label) for k, v in expected.items()}, by_key)

    def check_split(self, parent, entries, link, spec: dict[str, Any]) -> None:
        """A table split by name (ADR-35), checked row by row: each expected row is an entry,
        and fields the entries don't hold are compared on the record they link to."""
        r = self.r
        expected = spec["records"]
        records = self.records(entries)
        r.check(
            len(records) == len(expected),
            f"{entries.label}: {len(records)} records, expected {len(expected)}",
        )
        parents = {str(p.id): p for p in self.records(parent)}
        by_key: dict[str, Any] = {}
        if spec["key"] == "#row":
            origins = {
                str(o.record_id): o.source_rows
                for o in RecordOrigin.objects.filter(workspace=self.workspace, table_id=entries.id)
            }
            for rec in records:
                for n in origins.get(str(rec.id), [])[:1]:
                    by_key[_text(n)] = rec
        else:
            key_field = self.field(entries, spec["key"]) or self.field(parent, spec["key"])
            if not r.check(key_field is not None, f"{entries.label}: key {spec['key']!r} missing"):
                return
            for rec in records:
                holder = rec
                if key_field.id not in {f.id for f in entries.fields}:
                    holder = parents.get(str(rec.values.get(link.from_field)))
                if holder is not None:
                    by_key[_text(self.display(key_field, holder.values.get(key_field.id)))] = rec
        missing = [k for k in expected if _text(k) not in by_key]
        r.check(
            not missing,
            f"{entries.label}: {len(missing)} records not found by {spec['key']}, "
            f"e.g. {missing[:3]}",
        )
        renamed = spec.get("renamed", {})
        for label in spec.get("text", []):
            name = renamed.get(label, label)
            f = self.field(entries, name) or self.field(parent, name)
            if f is not None:
                r.check(
                    self.kind(f) == "text" or f.id in self.rel_by_field,
                    f"{entries.label}.{f.label} names things (codes, numbers, phones) but is "
                    f"{self.kind(f)}, not text",
                )
        for label in next(iter(expected.values()), {}):
            name = renamed.get(label, label)
            f = self.field(entries, name)
            if f is not None and f.id != link.from_field:
                self.check_field(entries, f, {k: v.get(label) for k, v in expected.items()}, by_key)
                continue
            f = self.field(parent, name)
            if not r.check(f is not None, f"{parent.label}: field {label!r} is missing"):
                continue
            through = {
                k: parents.get(str(rec.values.get(link.from_field))) for k, rec in by_key.items()
            }
            # Every row of a name holds the same value there, so the file's repeats of a
            # unique name aren't a problem: compare each row's value with its name's.
            self.check_field(
                parent,
                f,
                {k: v.get(label) for k, v in expected.items()},
                {k: p for k, p in through.items() if p is not None},
                repeats_ok=True,
            )

    def check_field(
        self,
        table,
        f,
        expected: dict[str, Any],
        by_key: dict[str, Any],
        *,
        repeats_ok: bool = False,
    ) -> None:
        r = self.r
        kind = self.kind(f)
        where = f"{table.label}.{f.label}"
        values = [v for v in expected.values() if v not in (None, "")]

        # The type fits the values: codes stay text, numbers stay numbers.
        if values and all(isinstance(v, str) for v in values) and kind in ("integer", "decimal"):
            r.check(False, f"{where} is {kind} but the file holds text such as {values[0]!r}")
        # Choices: every value in the file is one.
        if f.options:
            labels = {_text(o.label) for o in f.options}
            outside = sorted({str(v) for v in values if _text(v) not in labels})
            r.check(
                not outside,
                f"{where}: choices leave out {len(outside)} values in the file, e.g. {outside[:3]}",
            )
        # Unique: the file never repeats a unique field's value.
        if f.unique and not repeats_ok:
            repeats = [v for v, n in Counter(_text(v) for v in values).items() if n > 1]
            r.check(not repeats, f"{where} is unique but the file repeats {repeats[:3]}")

        rel = self.rel_by_field.get(f.id)
        target_titles = None
        if rel is not None:
            target = self.ssd.table_by_id(rel.to_table)
            target_titles = self.titles(target)
        wrong = 0
        for k, want in expected.items():
            rec = by_key.get(_text(k))
            if rec is None:
                continue
            got = rec.values.get(f.id)
            if rel is not None:
                ok = (want in (None, "") and not got) or (
                    bool(got) and _text(want) in target_titles.get(str(got), [])
                )
                shown = f"link to {target_titles.get(str(got)) if got else None}"
            else:
                got = self.display(f, got)
                ok = same_value(kind, want, got, scale=f.scale)
                shown = repr(got)
            if not ok:
                wrong += 1
                if wrong <= 3:
                    r.check(False, f"{where} for {k!r}: expected {want!r}, got {shown}")
        if wrong:
            r.wrong_values[(_text(table.label), _text(f.label))] = wrong
        if wrong > 3:
            r.check(False, f"{where}: {wrong - 3} more records differ")
        elif not wrong:
            r.checks += 1

    # Totals, stock, Ask and reports

    def ref(self, table, label: str) -> str:
        f = self.field(table, label)
        if f is None:
            raise KeyError(f"{table.label}.{label}")
        return f.id

    def to_ast(self, q: dict[str, Any]) -> dict[str, Any]:
        """A query written with table and field labels, in the engine's IDs."""
        table = self.table(q["table"])
        if table is None:
            raise KeyError(q["table"])

        def resolve(item: dict[str, Any]) -> dict[str, Any]:
            out = dict(item)
            t = table
            via = []
            for hop in item.get("via", []):
                link_field = self.field(t, hop)
                if link_field is None:
                    raise KeyError(f"{t.label}.{hop}")
                via.append(link_field.id)
                t = self.ssd.table_by_id(self.rel_by_field[link_field.id].to_table)
            if via:
                out["via"] = via
            if item.get("field"):
                f = self.field(t, item["field"])
                if f is None:
                    raise KeyError(f"{t.label}.{item['field']}")
                out["field"] = f.id
                value = item.get("value")
                if (
                    f.options
                    and isinstance(value, str | list)
                    and item.get("op") in ("eq", "in", "neq", "not_in")
                ):
                    keys = {_text(o.label): o.key for o in f.options}
                    if isinstance(value, list):
                        out["value"] = [keys.get(_text(v), v) for v in value]
                    else:
                        out["value"] = keys.get(_text(value), value)
            return out

        def related(item: dict[str, Any]) -> dict[str, Any]:
            """A related condition or column (ADR-33), its table and fields by label."""
            rel = item["related"]
            other = self.table(rel["table"])
            if other is None:
                raise KeyError(rel["table"])
            out_rel: dict[str, Any] = {"table": other.id}
            for name, t in (("link", other), ("on", other), ("to", table)):
                if rel.get(name):
                    out_rel[name] = self.ref(t, rel[name])
            # Matched by name in the recorded design, but a link to the base table in this
            # one: follow the link.
            link = self.rel_by_field.get(out_rel.get("on", ""))
            if link is not None and link.to_table == table.id:
                out_rel["link"] = out_rel.pop("on")
                out_rel.pop("to", None)
            if rel.get("where"):
                inner = self.to_ast({"table": other.label, "where": rel["where"]})
                out_rel["where"] = inner["where"]
            out = {**item, "related": out_rel}
            if item.get("field"):
                out["field"] = self.ref(other, item["field"])
            return out

        def condition(c: dict[str, Any]) -> dict[str, Any]:
            return related(c) if "related" in c else resolve(c)

        ast: dict[str, Any] = {"table": table.id}
        if q.get("where"):
            match = "any" if "any" in q["where"] else "all"
            ast["where"] = {match: [condition(c) for c in q["where"][match]]}
        if q.get("related"):
            ast["related"] = [related(r) for r in q["related"]]
        for name in ("group_by", "measures", "select"):
            if q.get(name):
                ast[name] = [resolve(i) for i in q[name]]
        for name in ("order_by", "limit"):
            if q.get(name):
                ast[name] = q[name]
        return ast

    def to_labels(self, ast: dict[str, Any]) -> dict[str, Any]:
        """A query in the engine's IDs, written with table and field labels (``to_ast``'s
        input)."""

        def table_label(tid: str) -> str:
            t = self.ssd.table_by_id(tid)
            return t.label if t else tid

        def field_label(table_id: str, fid: str) -> str:
            t = self.ssd.table_by_id(table_id)
            f = t.field_by_id(fid) if t else None
            return f.label if f else fid

        def resolve(item: dict[str, Any], tid: str) -> dict[str, Any]:
            out = dict(item)
            t = tid
            if item.get("via"):
                hops = []
                for hop in item["via"]:
                    hops.append(field_label(t, hop))
                    rel = self.rel_by_field.get(hop)
                    t = rel.to_table if rel else t
                out["via"] = hops
            if item.get("field"):
                out["field"] = field_label(t, item["field"])
                f = self.ssd.table_by_id(t).field_by_id(item["field"]) if t else None
                if f is not None and f.options and "value" in item:
                    labels = {o.key: o.label for o in f.options}
                    v = item["value"]
                    out["value"] = (
                        [labels.get(x, x) for x in v] if isinstance(v, list) else (labels.get(v, v))
                    )
            return out

        def related(item: dict[str, Any], base: str) -> dict[str, Any]:
            rel = dict(item["related"])
            other = rel["table"]
            out_rel: dict[str, Any] = {"table": table_label(other)}
            for name, t in (("link", other), ("on", other), ("to", base)):
                if rel.get(name):
                    out_rel[name] = field_label(t, rel[name])
            if rel.get("where"):
                out_rel["where"] = where(rel["where"], other)
            out = {**item, "related": out_rel}
            if item.get("field"):
                out["field"] = field_label(other, item["field"])
            return out

        def where(w: dict[str, Any], tid: str) -> dict[str, Any]:
            match = "any" if "any" in w else "all"
            return {
                match: [related(c, tid) if "related" in c else resolve(c, tid) for c in w[match]]
            }

        base = ast["table"]
        out: dict[str, Any] = {"table": table_label(base)}
        if ast.get("where"):
            out["where"] = where(ast["where"], base)
        if ast.get("related"):
            out["related"] = [related(r, base) for r in ast["related"]]
        for name in ("group_by", "measures", "select"):
            if ast.get(name):
                out[name] = [resolve(i, base) for i in ast[name]]
        for name in ("order_by", "limit"):
            if ast.get(name):
                out[name] = ast[name]
        return out

    def query(self, q: dict[str, Any]) -> dict[str, Any]:
        from apps.query.engine import run_query

        return run_query(self.workspace, self.to_ast(q), today=self.run.case.today).as_dict()

    def check_totals(self) -> None:
        for t in self.expected.get("totals", []):
            q = {
                "table": t["table"],
                "measures": [{"agg": t.get("agg", "sum"), "field": t["field"]}],
            }
            if t.get("where"):
                q["where"] = t["where"]
            where = f"{t.get('agg', 'sum')} of {t['table']}.{t['field']}"
            try:
                result = self.query(q)
            except Exception as exc:  # noqa: BLE001
                self.r.check(False, f"Total {where} couldn't run: {exc}")
                continue
            got = result["rows"][0].get("m0") if result["rows"] else None
            self.r.check(
                _close(t["value"], got), f"Total {where}: expected {t['value']}, got {got}"
            )

    def check_stock(self) -> None:
        for s in self.expected.get("stock", []):
            table = self.table(s["table"])
            if table is None:
                continue
            f = self.field(table, s.get("field", "In stock"))
            if not self.r.check(
                f is not None, f"{table.label} has no {s.get('field', 'In stock')!r} field"
            ):
                continue
            key = self.field(table, s["key"])
            got = {
                _text(rec.values.get(key.id)): rec.values.get(f.id) for rec in self.records(table)
            }
            wrong = [
                (k, v, got.get(_text(k)))
                for k, v in s["values"].items()
                if not _close(v, got.get(_text(k)))
            ]
            if wrong:
                self.r.wrong_values[(_text(table.label), _text(f.label))] = len(wrong)
            self.r.check(
                not wrong,
                f"{table.label}.{f.label}: {len(wrong)} records differ, e.g. "
                + "; ".join(f"{k}: expected {v}, got {g}" for k, v, g in wrong[:3]),
            )

    def check_ask(self) -> None:
        for item in self.expected.get("ask", []):
            question = item["q"]
            if self.run.live:
                contract = None  # the live AI writes its own query
            else:
                # A replayed live run asks what the live Ask asked (ask.json, by label).
                query = (self.run.case.ask or {}).get(question) or item["query"]
                try:
                    contract = _contract(self.to_ast(query), item)
                except KeyError as exc:
                    self.r.check(
                        False, f"Ask {question!r}: recorded query names {exc} which isn't there"
                    )
                    continue
            if self.run.live:
                response = self.run.api("post", "ask/", {"question": question})
            else:
                with override_provider(FakeProvider({"ask": contract})):
                    response = self.run.api("post", "ask/", {"question": question})
            if response.get("query"):
                # Saved with labels, so --design can replay it on a fresh build (new IDs).
                self.r.recorded.setdefault("ask", {})[question] = self.to_labels(response["query"])
            if not self.r.check(
                response["outcome"] == "answer" and response.get("result"),
                f"Ask {question!r} didn't answer: "
                f"{response.get('outcome')} {response.get('message')}",
            ):
                continue
            self.compare_answer(
                f"Ask {question!r}",
                response["result"],
                item["answer"],
                ordered=item.get("ordered", False),
            )
            for note in item.get("notes", []):
                self.r.check(
                    _text(note)
                    in _text(" ".join(response.get("result", {}).get("notes", []) or [])),
                    f"Ask {question!r}: missing note {note!r}",
                )

    def compare_answer(
        self, what: str, result: dict[str, Any], answer: list[list[Any]], *, ordered: bool = False
    ) -> None:
        """``answer`` rows are column values in the query's order: group keys (a linked
        record's title, a choice label or a date bucket) then measures. Rows are matched in
        order when ``ordered`` (a top-N), else as a set."""
        rows = []
        for row in result["rows"]:
            cells = []
            for c in result["columns"]:
                v = row.get(c["key"])
                if isinstance(v, dict):
                    v = v.get("title")
                if c.get("type") == "enum" and c.get("table_id"):
                    # A choice key shown as its label, as the app does (result.ts formatCell).
                    t = self.ssd.table_by_id(c["table_id"])
                    f = t.field_by_id(c["field_id"]) if t else None
                    if f is not None:
                        v = self.display(f, v)
                cells.append(v)
            rows.append(cells)

        def same(want: list[Any], got: list[Any]) -> bool:
            return len(got) >= len(want) and all(
                _close(w, g)
                if _decimal(w) is not None and not isinstance(w, str) or _is_amount(w)
                else _text(w) == _text(g if g is not None else "(none)")
                for w, g in zip(want, got, strict=False)
            )

        # Another design's Ask may answer the same question in another shape: the 30 clients
        # themselves for "how many", or each client's name with other columns. The facts must
        # still agree: as many records, and the same names.
        other_design = self.run.live or self.run.case.reference is not None
        if other_design and self._same_records(rows, answer):
            self.r.checks += 1
            return
        if not self.r.check(
            len(rows) == len(answer),
            f"{what}: {len(rows)} rows, expected {len(answer)}. "
            f"Got {rows[:6]}, expected {answer[:6]}",
        ):
            return
        if ordered:
            # In order, except that rows with the same numbers may come in any order.
            i = 0
            while i < len(answer):
                j = i
                while j + 1 < len(answer) and answer[j + 1][1:] == answer[i][1:]:
                    j += 1
                got_run = list(rows[i : j + 1])
                for want in answer[i : j + 1]:
                    match = next((g for g in got_run if same(want, g)), None)
                    if not self.r.check(
                        match is not None,
                        f"{what} row {i + 1}: expected {want}, got {rows[i : j + 1]}",
                    ):
                        return
                    got_run.remove(match)
                i = j + 1
            return
        left = list(rows)
        for want in answer:
            match = next((g for g in left if same(want, g)), None)
            if not self.r.check(
                match is not None, f"{what}: no row matches {want}; got {rows[:8]}"
            ):
                return
            left.remove(match)

    @staticmethod
    def _same_records(rows: list[list[Any]], answer: list[list[Any]]) -> bool:
        if len(answer) == 1 and len(answer[0]) == 1 and isinstance(answer[0][0], int):
            # A count, answered with the records counted.
            return len(rows) == answer[0][0] and (len(rows) != 1 or len(rows[0]) > 1)
        names = [w[0] for w in answer if w and isinstance(w[0], str)]
        if len(names) != len(answer) or len(rows) != len(answer):
            return False
        got = [{_text(c) for c in row if isinstance(c, str)} for row in rows]
        for name in names:
            hit = next((g for g in got if _text(name) in g), None)
            if hit is None:
                return False
            got.remove(hit)
        return True

    def check_reports(self) -> None:
        from apps.reports.models import Report
        from apps.reports.services import run_report

        expected = self.expected.get("reports")
        if expected is None:
            return
        reports = {r.starter_key: r for r in Report.objects.filter(workspace=self.workspace)}
        for key in self.expected.get("no_reports", []):
            self.r.check(
                key not in reports, f"Starter report {key!r} was made but doesn't fit this business"
            )
        for key, spec in expected.items():
            report = reports.get(key)
            if not self.r.check(
                report is not None, f"Starter report {key!r} wasn't made (have {sorted(reports)})"
            ):
                continue
            table = self.ssd.table_by_id(report.query.get("table"))
            if "table" in spec and not self.r.check(
                table is not None and _text(table.label) == _text(spec["table"]),
                f"Starter report {key!r} is on {table.label if table else None!r}, "
                f"expected {spec['table']!r}",
            ):
                continue
            try:
                result = run_report(
                    report, period=spec.get("period", "all"), today=self.run.case.today
                )
            except Exception as exc:  # noqa: BLE001
                self.r.check(False, f"Report {key!r} couldn't run: {exc}")
                continue
            if "rows" in spec:
                self.compare_answer(
                    f"Report {key!r}",
                    result.result.as_dict(),
                    spec["rows"],
                    ordered=spec.get("ordered", False),
                )

    def find(self, table, key_label: str, key: str):
        f = self.field(table, key_label)
        for rec in self.records(table):
            if f is not None and _text(self.display(f, rec.values.get(f.id))) == _text(key):
                return rec
        return None

    def check_new_records(self) -> None:
        """Type in a new record as the owner would, then check what Syntropy works out on it
        and on the records it links to (fills, row sums, totals and stock)."""
        for n, spec in enumerate(self.expected.get("new_records", []), 1):
            table = self.table(spec["table"])
            if table is None:
                continue
            what = f"New {table.label} record {n}"
            values: dict[str, Any] = {}
            for label, value in spec["values"].items():
                f = self.field(table, label)
                if not self.r.check(f is not None, f"{what}: no field {label!r}"):
                    return
                rel = self.rel_by_field.get(f.id)
                if rel is not None:
                    target = self.ssd.table_by_id(rel.to_table)
                    titles = self.titles(target)
                    rid = next((i for i, t in titles.items() if _text(value) in t), None)
                    if not self.r.check(
                        rid is not None, f"{what}: no {target.label} called {value!r}"
                    ):
                        return
                    value = rid
                elif f.options:
                    value = next(
                        (o.key for o in f.options if _text(o.label) == _text(value)), value
                    )
                values[f.id] = value
            # A design may require fields the case doesn't give (a waybill's payment method):
            # the owner would fill them in, so take the first record's value. Worked-out and
            # numbered fields fill themselves.
            first = next(iter(self.records(table)), None)
            for f in table.fields:
                if (
                    f.required
                    and f.id not in values
                    and f.rule is None
                    and not getattr(f, "generated", None)
                    and first is not None
                    and first.values.get(f.id) not in (None, "")
                ):
                    values[f.id] = first.values[f.id]
            response = self.run.client.post(
                f"/api/workspaces/{self.run.ws}/tables/{table.id}/records/",
                {"values": values},
                format="json",
            )
            if not self.r.check(
                response.status_code == 201, f"{what} was refused: {getattr(response, 'data', '')}"
            ):
                continue
            self._records.clear()
            record = self.store.get(table.id, response.data["id"])
            for label, want in spec.get("expect", {}).items():
                f = self.field(table, label)
                got = self.display(f, record.values.get(f.id)) if f else None
                rel = self.rel_by_field.get(f.id) if f else None
                if rel is not None:
                    # A link (filled in from another link): the record it points at.
                    names = self.titles(self.ssd.table_by_id(rel.to_table)).get(str(got), [])
                    self.r.check(
                        _text(want) in names,
                        f"{what}: {label} expected {want!r}, got {names or got!r}",
                    )
                    continue
                self.r.check(
                    f is not None and same_value(self.kind(f), want, got, scale=f.scale),
                    f"{what}: {label} expected {want!r}, got {got!r}",
                )
            for effect in spec.get("effects", []):
                t = self.table(effect["table"])
                rec = self.find(t, effect["key"], effect["record"]) if t else None
                f = self.field(t, effect["field"]) if t else None
                got = rec.values.get(f.id) if rec is not None and f is not None else None
                want = effect["value"]
                if f is not None and (f.options or self.kind(f) in ("text", "date")):
                    ok = same_value(self.kind(f), want, self.display(f, got))
                else:
                    ok = _close(want, got)
                self.r.check(
                    ok,
                    f"{what}: {effect['table']}.{effect['field']} of {effect['record']!r} "
                    f"expected {effect['value']}, got {got}",
                )


def _is_amount(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"-?\d+(\.\d+)?", value))


def _close(want: Any, got: Any, places: int = 2) -> bool:
    w, g = _decimal(want), _decimal(got)
    if w is None or g is None:
        return want in (None, "") and got in (None, "")
    return abs(w - g) <= Decimal(1).scaleb(-places) / 2 + Decimal("1e-9")


def _contract(ast: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    from apps.ai.ask import from_ast

    return from_ast(
        ast, interpretation=item.get("interpretation", item["q"]), title=item["q"][:120]
    )


def describe_rules(ssd) -> list[str]:
    """Each worked-out field and its rule, in one line each (for reports and debugging)."""
    out = []
    for t in ssd.tables:
        for f in t.fields:
            if f.rule is not None or f.balance is not None or f.generated is not None:
                rule = f.rule.model_dump(mode="json", exclude_none=True) if f.rule else None
                bal = "balance" if f.balance is not None else ""
                gen = "generated" if f.generated is not None else ""
                out.append(f"{t.label}.{f.label}: {bal}{gen}{rule if rule else ''}")
    return out
