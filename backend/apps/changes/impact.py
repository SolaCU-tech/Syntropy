"""The impact preview: what a change does, in plain words, before the owner approves it.

Spec section 19: "new field, affected forms and reports, existing records stay unchanged",
with a before/after view. Worked out from the structure before and after the change and the
records the change would write to; nothing is written here.
"""

from __future__ import annotations

from typing import Any

from apps.reports.models import Report
from apps.storage.models import BusinessRecord, RecordRelationship

from .operations import (
    AddChoice,
    AddField,
    AddLink,
    AddReport,
    AddTable,
    ConvertToChoice,
    ConvertToLink,
    MergeRecords,
    SetValues,
    dump,
)

MAX_EXAMPLES = 10


def _labels(table: dict[str, Any]) -> list[str]:
    return [f["label"] for f in table["fields"]]


def _one(label: str) -> str:
    from .operations import _one as singular

    return singular(label)


def _title_id(table: dict[str, Any]) -> str | None:
    return next((f["id"] for f in table["fields"] if f.get("display_role") == "title"), None)


def _shown(field: dict[str, Any] | None, value: Any, names: dict[str, str]) -> str:
    if value is None or value == "":
        return "(empty)"
    if field is None:
        return str(value)
    if field.get("type") == "reference":
        return names.get(str(value), "(a record)")
    if field.get("type") == "enum":
        return next((o["label"] for o in field.get("options", []) if o["key"] == value), value)
    if field.get("type") == "boolean":
        return "Yes" if value else "No"
    return str(value)


def preview(workspace, before: dict[str, Any], after: dict[str, Any], ops: list[Any]) -> dict:
    tables_before = {t["id"]: t for t in before["tables"]}
    tables_after = {t["id"]: t for t in after["tables"]}
    from .operations import RESTRUCTURE_OPS

    if len(ops) == 1 and isinstance(ops[0], RESTRUCTURE_OPS):
        return _restructure_preview(workspace, before, after, ops[0])
    lines: list[str] = []
    forms: list[str] = []
    touched: dict[str, None] = {}
    writes: dict[str, set[str]] = {}  # table -> record IDs the change writes to
    examples: list[dict[str, Any]] = []
    merges: list[tuple[MergeRecords, int]] = []
    wanted_names: set[str] = set()
    pending_examples: list[tuple[str, str, str, Any, Any]] = []  # table, record, field, b, a

    for op in ops:
        if isinstance(op, AddField):
            table = tables_after[op.table]
            touched[op.table] = None
            filled = len(op.fill)
            lines.append(
                f"Adds a {op.field.label} field to {table['label']}."
                + (f" It is filled in on {filled:,} records." if filled else "")
            )
            forms.append(f"The {_one(table['label'])} form gets a {op.field.label} box.")
            writes.setdefault(op.table, set()).update(op.fill)
            for rid, value in list(op.fill.items())[:MAX_EXAMPLES]:
                pending_examples.append((op.table, rid, op.field.field_id, None, value))
        elif isinstance(op, AddChoice):
            table = tables_after[op.table]
            field = next(f for f in table["fields"] if f["id"] == op.field)
            touched[op.table] = None
            lines.append(
                f"Adds {op.label} to the choices for {field['label']} in {table['label']}."
            )
        elif isinstance(op, AddTable):
            touched[op.table_id] = None
            names = ", ".join(f.label for f in [op.title, *op.fields])
            lines.append(f"Adds a new table, {op.label}, with {names}.")
            forms.append(f"A new {_one(op.label)} form.")
        elif isinstance(op, AddLink):
            table = tables_after[op.table]
            target = tables_after[op.to_table]
            touched[op.table] = None
            filled = len(op.fill)
            lines.append(
                f"Links {table['label']} to {target['label']} with a {op.label} field."
                + (f" {filled:,} records get their link." if filled else "")
            )
            forms.append(f"The {_one(table['label'])} form lets you pick a {op.label}.")
            writes.setdefault(op.table, set()).update(op.fill)
            for rid, value in list(op.fill.items())[:MAX_EXAMPLES]:
                pending_examples.append((op.table, rid, op.field_id, None, value))
        elif isinstance(op, SetValues):
            table = tables_after[op.table]
            touched[op.table] = None
            records = {c.record for c in op.changes}
            fields = {c.field for c in op.changes}
            field_names = ", ".join(f["label"] for f in table["fields"] if f["id"] in fields)
            lines.append(f"Changes {field_names} on {len(records):,} {table['label']} records.")
            writes.setdefault(op.table, set()).update(records)
            for c in op.changes[:MAX_EXAMPLES]:
                pending_examples.append((op.table, c.record, c.field, c.before, c.after))
        elif isinstance(op, ConvertToChoice):
            table = tables_after[op.table]
            field = next(f for f in table["fields"] if f["id"] == op.field)
            touched[op.table] = None
            rows = _rows_with(workspace, op.table, op.field)
            labels = {o.key: o.label for o in op.options}
            shown = ", ".join(o.label for o in op.options[:8])
            more = len(op.options) - 8
            lines.append(
                f"Turns {field['label']} in {table['label']} into a list of choices: {shown}"
                + (f" and {more} more." if more > 0 else ".")
            )
            lines.append(
                f"{len(rows):,} records keep their {field['label']}, now picked from the list."
            )
            forms.append(
                f"The {_one(table['label'])} form shows {field['label']} as a list to pick from."
            )
            writes.setdefault(op.table, set()).update(rid for rid, _v in rows)
            respelled = [
                (rid, v)
                for rid, v in rows
                if isinstance(v, str) and labels.get(op.mapping.get(_norm(v), "")) not in (v, None)
            ]
            for rid, v in respelled[:MAX_EXAMPLES]:
                pending_examples.append((op.table, rid, op.field, v, labels[op.mapping[_norm(v)]]))
            if respelled:
                lines.append(
                    f"{len(respelled):,} of them were spelled another way and get the "
                    "list's spelling."
                )
        elif isinstance(op, ConvertToLink):
            table = tables_after[op.table]
            target = tables_after[op.to_table]
            field = next(f for f in table["fields"] if f["id"] == op.field)
            touched[op.table] = None
            rows = _rows_with(workspace, op.table, op.field)
            lines.append(
                f"Turns {field['label']} in {table['label']} into a link to {target['label']}. "
                f"{len(rows):,} records are linked to the {_one(target['label'])} with the "
                "same name."
            )
            if op.create:
                names = ", ".join(n.name for n in op.create[:8])
                more = len(op.create) - 8
                lines.append(
                    f"Adds {len(op.create):,} {target['label']} records for names that aren't "
                    f"there yet: {names}" + (f" and {more} more." if more > 0 else ".")
                )
            forms.append(
                f"The {_one(table['label'])} form lets you pick {field['label']} from "
                f"{target['label']}."
            )
            writes.setdefault(op.table, set()).update(rid for rid, _v in rows)
        elif isinstance(op, AddReport):
            table = tables_after.get(str(op.query.get("table")))
            lines.append(
                f"Adds a report, {op.title}, to Reports"
                + (f": {op.description}" if op.description else ".")
            )
            if table is not None:
                lines.append(f"It reads {table['label']}. No records change.")
        elif isinstance(op, MergeRecords):
            table = tables_after[op.table]
            touched[op.table] = None
            incoming = [r["id"] for r in after["relationships"] if r["to_table"] == op.table]
            moved = RecordRelationship.objects.filter(
                workspace=workspace, relationship_id__in=incoming, to_record_id__in=op.merge
            ).count()
            merges.append((op, moved))
            writes.setdefault(op.table, set()).update([op.keep, *op.merge])
            wanted_names.update([op.keep, *op.merge])

    # Names of the records in the examples, and of records they link to.
    wanted: set[str] = set(wanted_names)
    for _t, rid, _f, b, a in pending_examples:
        wanted.add(rid)
        wanted.update(str(v) for v in (b, a) if isinstance(v, str))
    names = _names(workspace, tables_after, wanted)
    for op, moved in merges:
        table = tables_after[op.table]
        others = ", ".join(names.get(m, "(a record)") for m in op.merge)
        lines.append(
            f"Keeps {names.get(op.keep, '(a record)')} in {table['label']} and removes "
            f"{others}, which look like the same {_one(table['label'])} entered again."
        )
        if moved:
            lines.append(f"{moved:,} linked records move to {names.get(op.keep, 'it')}.")
        fields = {f["id"]: f for f in table["fields"]}
        for fid, value in op.values.items():
            examples.append(
                {
                    "table": table["label"],
                    "record_id": op.keep,
                    "record": names.get(op.keep, "(a record)"),
                    "field": fields.get(fid, {}).get("label", fid),
                    "before": "(empty)",
                    "after": _shown(fields.get(fid), value, names),
                }
            )
    for table_id, rid, field_id, b, a in pending_examples[:MAX_EXAMPLES]:
        table = tables_after[table_id]
        field = next((f for f in table["fields"] if f["id"] == field_id), None)
        examples.append(
            {
                "table": table["label"],
                "record_id": rid,
                "record": names.get(rid, "(a record)"),
                "field": field["label"] if field else field_id,
                "before": _shown(field, b, names),
                "after": _shown(field, a, names),
            }
        )

    changed = sum(len(ids) for ids in writes.values())
    total = BusinessRecord.objects.filter(workspace=workspace, table_id__in=list(touched)).count()
    unchanged = max(total - changed, 0)
    if unchanged and not changed:
        lines.append(f"The {unchanged:,} records already there stay as they are.")
    elif unchanged:
        lines.append(f"The other {unchanged:,} records stay as they are.")

    reports = [
        {"id": str(r.id), "title": r.title}
        for r in Report.objects.filter(workspace=workspace)
        if str((r.query or {}).get("table")) in touched
    ]
    return {
        "lines": lines,
        "forms": forms,
        "reports": reports,
        "records": {"changed": changed, "unchanged": unchanged},
        "tables": [
            {
                "id": tid,
                "label": tables_after[tid]["label"],
                "new": tid not in tables_before,
                "before": _labels(tables_before[tid]) if tid in tables_before else [],
                "after": _labels(tables_after[tid]),
            }
            for tid in touched
        ],
        "examples": examples,
        "operations": dump(ops),
    }


def _restructure_preview(workspace, before, after, op) -> dict[str, Any]:
    from . import restructure

    tables_before = {t["id"]: t for t in before["tables"]}
    tables_after = {t["id"]: t for t in after["tables"]}
    plan = restructure.plan(workspace, before, op)  # refuses what the data won't allow
    touched = list(dict.fromkeys(plan.touched + ([op.table_id] if op.op == "split_table" else [])))
    total = BusinessRecord.objects.filter(workspace=workspace, table_id__in=touched).count()
    unchanged = max(total - plan.changed, 0)
    lines = list(plan.lines)
    if unchanged and plan.changed:
        lines.append(f"The other {unchanged:,} records keep their values.")
    lines.append("You can undo this until something comes to depend on it.")
    reports = [
        {"id": str(r.id), "title": r.title}
        for r in Report.objects.filter(workspace=workspace)
        if str((r.query or {}).get("table")) in touched
    ]
    return {
        "lines": lines,
        "forms": plan.forms,
        "reports": reports,
        "records": {"changed": plan.changed, "unchanged": unchanged},
        "tables": [
            {
                "id": tid,
                "label": tables_after[tid]["label"],
                "new": tid not in tables_before,
                "before": _labels(tables_before[tid]) if tid in tables_before else [],
                "after": _labels(tables_after[tid]),
            }
            for tid in touched
            if tid in tables_after
        ],
        "examples": plan.examples,
        "operations": dump([op]),
        "restructure": True,
    }


def _norm(text: Any) -> str:
    from .quality import norm

    return norm(text)


def _rows_with(workspace, table_id: str, field_id: str) -> list[tuple[str, Any]]:
    """(record ID, value) for the table's records that have a value in the field."""
    return [
        (str(rid), (data or {}).get(field_id))
        for rid, data in BusinessRecord.objects.filter(
            workspace=workspace, table_id=table_id, data__has_key=field_id
        ).values_list("id", "data")
        if (data or {}).get(field_id) not in (None, "")
    ]


def _names(workspace, tables: dict[str, dict[str, Any]], ids: set[str]) -> dict[str, str]:
    import uuid

    valid = []
    for i in ids:
        try:
            valid.append(uuid.UUID(i))
        except ValueError:
            continue
    out: dict[str, str] = {}
    for rid, table_id, data in BusinessRecord.objects.filter(
        workspace=workspace, id__in=valid
    ).values_list("id", "table_id", "data"):
        table = tables.get(table_id)
        title = _title_id(table) if table else None
        name = (data or {}).get(title) if title else None
        out[str(rid)] = str(name) if name not in (None, "") else "(a record)"
    return out


def risk(preview_: dict[str, Any]) -> str:
    changed = preview_["records"]["changed"]
    ops = preview_.get("operations") or [{}]
    if preview_.get("restructure") and ops[0].get("op") != "rename":
        return "medium" if changed <= 50 else "high"
    if changed == 0:
        return "low"
    return "medium" if changed <= 50 else "high"
