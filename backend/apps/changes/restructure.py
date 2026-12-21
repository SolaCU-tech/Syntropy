"""Restructuring an existing workspace (Phase 7, step 5; spec section 19).

Five changes go beyond adding: rename a table or field, retire a field, change a field's
type, move fields to the record they link to, and split fields off into a table of their
own. Each goes through the approval engine like any other change (``engine.py``): proposed
with a preview worked out against every record, approved by the owner, published as a new
structure version, logged in Activity, and undoable.

The rules that keep them safe:

* **Checked against the data first.** ``plan`` reads every record and refuses, with examples,
  what the data doesn't allow: a value that can't become a number or a date, two different
  phones on sales of the same customer, a field a report, rule or link still uses. Nothing is
  ever rounded, guessed or dropped to make a change fit.
* **Nothing is lost.** Values a change takes out of records (a retired field, fields moved
  or split away) are kept with the change, and type changes keep every original value, so
  undo writes back exactly what was there.
* **Undo puts the structure from before back.** It needs the structure not to have changed
  since (undo later changes first), and refuses, with the reason, when something has come to
  depend on the change: records added to a split-off table, values edited since, a report
  using a moved field.
"""

from __future__ import annotations

import copy
import json
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.ingestion.cells import (
    Certainty,
    DateOrder,
    date_readings,
    is_blank,
    parse_boolean,
    parse_date,
    parse_integer,
    parse_number,
)
from apps.schema_registry.ssd.naming import make_machine_key
from apps.storage.models import BusinessRecord, RecordRelationship, UniqueValue

from .operations import (
    DECIMAL_SCALE,
    ChangeError,
    ChangeType,
    MoveFields,
    Rename,
    RetireField,
    SplitTable,
    _field,
    _free_label,
    _one,
    _table,
)

MAX_EXAMPLES = 5

# Which types a field can change to. "money" is a decimal shown as money.
ALLOWED: dict[str, set[str]] = {
    "text": {"integer", "decimal", "money", "date", "boolean"},
    "integer": {"text", "decimal", "money"},
    "decimal": {"text", "integer", "money"},
    "money": {"text", "integer", "decimal"},
    "date": {"text"},
    "boolean": {"text"},
    "enum": {"text"},
}
TYPE_WORDS = {
    "text": "text",
    "integer": "a whole number",
    "decimal": "a number",
    "money": "an amount of money",
    "date": "a date",
    "boolean": "yes or no",
    "enum": "a list of choices",
    "reference": "a link",
    "datetime": "a date and time",
}


# --- Small helpers --------------------------------------------------------------------------


def kind(field_doc: dict[str, Any]) -> str:
    """The field's type as the owner sees it: decimals shown as money are "money"."""
    if field_doc.get("type") == "decimal" and field_doc.get("display_role") == "money":
        return "money"
    return str(field_doc.get("type"))


def _worked_out(field_doc: dict[str, Any]) -> bool:
    return bool(field_doc.get("rule") or field_doc.get("balance") or field_doc.get("generated"))


def _title(table: dict[str, Any]) -> dict[str, Any] | None:
    return next((f for f in table["fields"] if f.get("display_role") == "title"), None)


def _empty(value: Any) -> bool:
    return value is None or value == ""


def _norm(value: Any) -> str:
    return " ".join(str(value).split()).casefold()


def _shown(field_doc: dict[str, Any], value: Any) -> str:
    if _empty(value):
        return "(empty)"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if field_doc.get("type") == "enum":
        return next(
            (o["label"] for o in field_doc.get("options", []) if o["key"] == value), str(value)
        )
    return str(value)


def _rows(workspace, table_id: str, field_ids: list[str] | None = None) -> list[BusinessRecord]:
    qs = BusinessRecord.objects.filter(workspace=workspace, table_id=table_id)
    if field_ids:
        from django.db.models import Q

        any_key = Q()
        for fid in field_ids:
            any_key |= Q(data__has_key=fid)
        qs = qs.filter(any_key)
    return list(qs.order_by("created_at", "id"))


def _save(rows: list[BusinessRecord], version) -> None:
    """Write rows changed in bulk, under the published version that fits their values."""
    now = timezone.now()
    for row in rows:
        row.version += 1
        row.updated_at = now
        row.schema_version_id = version.pk
    BusinessRecord.objects.bulk_update(
        rows, ["data", "version", "updated_at", "schema_version"], batch_size=500
    )


def _usage(
    workspace,
    doc: dict[str, Any],
    ids: set[str],
    *,
    allow: set[str] = frozenset(),
    reports: bool = True,
) -> list[str]:
    """What still uses any of ``ids``, in plain words: other fields' rules, links, reports."""
    from apps.reports.models import Report

    reasons: list[str] = []
    for table in doc["tables"]:
        for f in table["fields"]:
            if f["id"] in ids or f["id"] in allow:
                continue
            text = json.dumps({k: v for k, v in f.items() if k not in ("id", "key")})
            if any(i in text for i in ids):
                reasons.append(f"{f['label']} in {table['label']} is worked out from it.")
    for rel in doc.get("relationships", []):
        if rel["id"] in allow:
            continue
        if rel.get("to_field") in ids or rel.get("from_field") in ids:
            reasons.append("A link between tables uses it.")
    for report in Report.objects.filter(workspace=workspace) if reports else []:
        text = json.dumps([report.query, report.date_field])
        if any(i in text for i in ids):
            reasons.append(f"The report {report.title} uses it.")
    return list(dict.fromkeys(reasons))


def _refuse_if_used(
    workspace, doc, ids: set[str], what: str, *, allow=frozenset(), reports: bool = True
) -> None:
    reasons = _usage(workspace, doc, ids, allow=set(allow), reports=reports)
    if reasons:
        raise ChangeError(f"{what} can't change yet. " + " ".join(reasons[:3]))


def _copy_field(src: dict[str, Any], new_id: str, taken: set[str]) -> dict[str, Any]:
    """A copy of a field for another table: same type and choices, a new ID and key."""
    out = {
        k: copy.deepcopy(v)
        for k, v in src.items()
        if k not in ("id", "key", "required", "unique", "default", "provenance")
    }
    if out.get("display_role") == "title":
        out.pop("display_role")
    out["id"] = new_id
    out["key"] = make_machine_key(src["label"], taken)
    taken.add(out["key"])
    return out


def _drop_mappings(doc: dict[str, Any], field_ids: set[str]) -> None:
    doc["source_mappings"] = [
        m for m in doc.get("source_mappings", []) if m.get("field") not in field_ids
    ]


# --- The structure after the change ----------------------------------------------------------


def structure(doc: dict[str, Any], op: Any, *, currency: str) -> dict[str, Any]:
    """Apply one restructuring operation to (a copy of) the structure document."""
    if isinstance(op, Rename):
        table = _table(doc, op.table)
        if op.field is None:
            others = [t for t in doc["tables"] if t["id"] != op.table]
            _free_label(others, op.label, "The workspace")
            table["label"] = op.label
        else:
            f = _field(table, op.field)
            _free_label(
                [x for x in table["fields"] if x["id"] != op.field], op.label, table["label"]
            )
            f["label"] = op.label
    elif isinstance(op, RetireField):
        table = _table(doc, op.table)
        f = _field(table, op.field)
        table["fields"] = [x for x in table["fields"] if x["id"] != op.field]
        if f.get("type") == "reference":
            doc["relationships"] = [
                r for r in doc["relationships"] if r.get("from_field") != op.field
            ]
        _drop_mappings(doc, {op.field})
    elif isinstance(op, ChangeType):
        table = _table(doc, op.table)
        f = _field(table, op.field)
        index = table["fields"].index(f)
        table["fields"][index] = _retyped(f, op.to, currency)
    elif isinstance(op, MoveFields):
        table = _table(doc, op.table)
        target = _table(doc, _link_target(doc, op.table, op.via))
        taken = {x["key"] for x in target["fields"]}
        for fid in op.fields:
            f = _field(table, fid)
            _free_label(target["fields"], f["label"], target["label"])
            target["fields"].append(_copy_field(f, op.new_ids[fid], taken))
        table["fields"] = [x for x in table["fields"] if x["id"] not in op.fields]
        _drop_mappings(doc, set(op.fields))
    elif isinstance(op, SplitTable):
        table = _table(doc, op.table)
        _free_label(doc["tables"], op.label, "The workspace")
        taken: set[str] = set()
        moved = [_field(table, fid) for fid in op.fields]
        title_src = _field(table, op.title)
        title = _copy_field(title_src, op.new_ids[op.title], taken)
        title["display_role"] = "title"
        title["required"] = True
        rest = [_copy_field(f, op.new_ids[f["id"]], taken) for f in moved if f["id"] != op.title]
        doc["tables"].append(
            {
                "id": op.table_id,
                "key": make_machine_key(op.label, {t["key"] for t in doc["tables"]}),
                "label": op.label,
                "fields": [title, *rest],
            }
        )
        link_label = op.link_label or title_src["label"]
        remaining = [x for x in table["fields"] if x["id"] not in op.fields]
        _free_label(remaining, link_label, table["label"])
        index = min(table["fields"].index(f) for f in moved)
        link = {
            "id": op.field_id,
            "key": make_machine_key(link_label, {x["key"] for x in remaining}),
            "label": link_label,
            "type": "reference",
        }
        kept_before = [x for x in table["fields"][:index] if x["id"] not in op.fields]
        kept_after = [x for x in table["fields"][index:] if x["id"] not in op.fields]
        table["fields"] = [*kept_before, link, *kept_after]
        doc["relationships"].append(
            {
                "id": op.relationship_id,
                "from_table": op.table,
                "from_field": op.field_id,
                "to_table": op.table_id,
                "cardinality": "many_to_one",
                "optional": True,
                "on_delete": "restrict",
                "description": f"Each {_one(table['label'])} may belong to one {_one(op.label)}"[
                    :120
                ],
            }
        )
        _drop_mappings(doc, set(op.fields))
    return doc


def _retyped(f: dict[str, Any], to: str, currency: str) -> dict[str, Any]:
    keep = {k: f[k] for k in ("id", "key", "label", "description", "required") if k in f}
    if f.get("unique") and to != "boolean":
        keep["unique"] = True
    if f.get("display_role") in ("title",) and to == "text":
        keep["display_role"] = "title"
    if to == "money":
        return {
            **keep,
            "type": "decimal",
            "precision": 14,
            "scale": 2,
            "currency": currency,
            "display_role": "money",
        }
    if to == "decimal":
        return {**keep, "type": "decimal", "precision": 18, "scale": DECIMAL_SCALE}
    if to == "date" and f.get("display_role") == "date":
        keep["display_role"] = "date"
    return {**keep, "type": to}


def _link_target(doc: dict[str, Any], table_id: str, via: str) -> str:
    rel = next(
        (
            r
            for r in doc.get("relationships", [])
            if r["from_table"] == table_id and r["from_field"] == via
        ),
        None,
    )
    if rel is None or rel.get("cardinality", "many_to_one") != "many_to_one":
        raise ChangeError("The fields can only move along a link to one record.")
    return rel["to_table"]


def title_for(doc: dict[str, Any], op: Any) -> str:
    """The proposal's title, in the owner's words."""
    table = _table(doc, op.table)
    if isinstance(op, Rename):
        what = table["label"] if op.field is None else _field(table, op.field)["label"]
        return f"Rename {what} to {op.label}"
    if isinstance(op, RetireField):
        return f"Retire {_field(table, op.field)['label']} from {table['label']}"
    if isinstance(op, ChangeType):
        return f"Make {_field(table, op.field)['label']} {TYPE_WORDS[op.to]}"
    names = ", ".join(_field(table, fid)["label"] for fid in op.fields)
    if isinstance(op, MoveFields):
        target = _table(doc, _link_target(doc, op.table, op.via))
        return f"Move {names} from {table['label']} to {target['label']}"
    return f"Split {names} from {table['label']} into {op.label}"


# --- Checking the data: the plan ---------------------------------------------------------------


@dataclass
class Plan:
    """What the change will do to the records, worked out from all of them."""

    lines: list[str] = field(default_factory=list)
    forms: list[str] = field(default_factory=list)
    examples: list[dict[str, Any]] = field(default_factory=list)
    touched: list[str] = field(default_factory=list)
    changed: int = 0
    # change_type: {record ID: (old, new)}
    converted: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    # move_fields: {target record ID: {field: value}}; split_table: {name key: group}
    groups: dict[str, dict[str, Any]] = field(default_factory=dict)
    # split_table: {source record ID: name key}
    members: dict[str, str] = field(default_factory=dict)
    date_order: str | None = None


def plan(workspace, before: dict[str, Any], op: Any) -> Plan:
    """Check the change against every record; refuse with the reason when the data won't
    allow it. Returns what it will do, for the preview and for applying it."""
    if isinstance(op, Rename):
        return _plan_rename(before, op)
    if isinstance(op, RetireField):
        return _plan_retire(workspace, before, op)
    if isinstance(op, ChangeType):
        return _plan_type(workspace, before, op)
    if isinstance(op, MoveFields):
        return _plan_move(workspace, before, op)
    if isinstance(op, SplitTable):
        return _plan_split(workspace, before, op)
    raise ChangeError("This isn't a restructuring change.")  # pragma: no cover


def _plan_rename(before, op: Rename) -> Plan:
    table = _table(before, op.table)
    p = Plan(touched=[op.table])
    if op.field is None:
        p.lines.append(f"Renames the table {table['label']} to {op.label}.")
    else:
        f = _field(table, op.field)
        p.lines.append(f"Renames {f['label']} in {table['label']} to {op.label}.")
        p.forms.append(f"The {_one(table['label'])} form shows the new name.")
    p.lines.append("Records, forms and reports keep working: only the name changes.")
    return p


def _plan_retire(workspace, before, op: RetireField) -> Plan:
    table = _table(before, op.table)
    f = _field(table, op.field)
    if f.get("display_role") == "title":
        raise ChangeError(
            f"{f['label']} names each {_one(table['label'])}, so it can't be retired."
        )
    if len(table["fields"]) == 1:
        raise ChangeError(f"{f['label']} is the only field in {table['label']}.")
    rel = next((r for r in before["relationships"] if r.get("from_field") == op.field), None)
    if any(r.get("to_field") == op.field for r in before["relationships"]):
        raise ChangeError(f"Other records link to {f['label']}, so it can't be retired.")
    _refuse_if_used(workspace, before, {op.field}, f["label"], allow={rel["id"]} if rel else set())
    if f.get("type") == "reference":
        count = (
            RecordRelationship.objects.filter(
                workspace=workspace, relationship_id=rel["id"]
            ).count()
            if rel
            else 0
        )
    else:
        count = BusinessRecord.objects.filter(
            workspace=workspace, table_id=op.table, data__has_key=op.field
        ).count()
    p = Plan(touched=[op.table], changed=count)
    p.lines.append(
        f"Retires {f['label']} from {table['label']}: it leaves the forms, the table and "
        "new imports."
    )
    if count:
        p.lines.append(
            f"The {count:,} values already typed are kept with this change, and come back "
            "if you undo it."
        )
    p.forms.append(f"The {_one(table['label'])} form no longer asks for {f['label']}.")
    return p


def _convert(f: dict[str, Any], to: str, value: Any, order: DateOrder) -> tuple[bool, Any]:
    """(converted?, new value) for one stored value. Never rounds or guesses."""
    if _empty(value):
        return True, None
    src = kind(f)
    if to == "text":
        return True, _shown(f, value)
    if src == "text":
        text = str(value)
        if is_blank(text):
            return True, None
        if to == "integer":
            parsed = parse_integer(text)
        elif to == "decimal":
            parsed = parse_number(text, scale=DECIMAL_SCALE)
        elif to == "money":
            parsed = parse_number(text, scale=2, money=True)
        elif to == "date":
            parsed = parse_date(text, order)
        else:
            parsed = parse_boolean(text)
        return (True, parsed.value) if parsed.certainty == Certainty.CERTAIN else (False, None)
    # Between numbers.
    d = Decimal(str(value))
    if to == "integer":
        if d != d.to_integral_value():
            return False, None
        return True, int(d)
    scale = 2 if to == "money" else DECIMAL_SCALE
    q = d.quantize(Decimal(1).scaleb(-scale))
    if q != d:
        return False, None
    return True, format(q, "f")


def _date_order(values: list[str]) -> str:
    """The order dates written like 3/12/2026 are in, from the ones that can only be read
    one way; day first when none tells."""
    votes = Counter()
    for v in values:
        day_first, month_first, fixed = date_readings(v)
        if fixed or (day_first is None) == (month_first is None):
            continue
        votes["day_first" if day_first else "month_first"] += 1
    if votes["day_first"] and votes["month_first"]:
        raise ChangeError(
            "Some dates are written day first and others month first, so they can't be "
            "read safely. Make them the same first."
        )
    return "month_first" if votes["month_first"] else "day_first"


def _plan_type(workspace, before, op: ChangeType) -> Plan:
    from apps.schema_registry.ssd.models import FieldDef
    from apps.storage.values import unique_key

    table = _table(before, op.table)
    f = _field(table, op.field)
    src = kind(f)
    if src == op.to or (src == "decimal" and op.to == "decimal"):
        raise ChangeError(f"{f['label']} is {TYPE_WORDS[src]} already.")
    if _worked_out(f):
        raise ChangeError(f"{f['label']} is worked out, so its type can't change.")
    if op.to not in ALLOWED.get(src, set()):
        raise ChangeError(
            f"{f['label']} can't change from {TYPE_WORDS.get(src, src)} to {TYPE_WORDS[op.to]}."
        )
    if f.get("display_role") == "title":
        raise ChangeError(f"{f['label']} names each {_one(table['label'])}, so it stays text.")
    # Reports are pointed at the new values when it's applied (and checked to still run).
    _refuse_if_used(workspace, before, {op.field}, f["label"], reports=False)
    rows = [
        r
        for r in _rows(workspace, op.table, [op.field])
        if not _empty((r.data or {}).get(op.field))
    ]
    order_name = op.date_order
    if op.to == "date" and order_name is None:
        order_name = _date_order([str(r.data[op.field]) for r in rows])
        op.date_order = order_name
    order = DateOrder(order_name or "day_first")
    p = Plan(touched=[op.table], date_order=order_name)
    failed: list[Any] = []
    emptied = 0
    for row in rows:
        old = row.data[op.field]
        ok, new = _convert(f, op.to, old, order)
        if not ok:
            failed.append(old)
            continue
        if _empty(new):
            emptied += 1
        p.converted[str(row.id)] = (old, new)
    if failed:
        shown = ", ".join(f"'{v}'" for v in list(dict.fromkeys(map(str, failed)))[:MAX_EXAMPLES])
        raise ChangeError(
            f"{len(failed):,} {f['label']} values can't become {TYPE_WORDS[op.to]}, for "
            f"example {shown}. Correct them first, then try again."
        )
    if emptied and f.get("required"):
        raise ChangeError(
            f"{emptied:,} {f['label']} values (like '-' or 'n/a') would become empty, but "
            f"{f['label']} must be filled in. Correct them first."
        )
    new_def = _retyped(f, op.to, workspace.currency)
    if new_def.get("unique"):
        model = FieldDef.model_validate(new_def)
        keys = Counter(
            unique_key(model, new) for _o, new in p.converted.values() if not _empty(new)
        )
        same = [k for k, n in keys.items() if n > 1]
        if same:
            raise ChangeError(
                f"{f['label']} must be different on every record, and {len(same):,} values "
                f"would become the same, for example {same[0]}."
            )
    p.changed = len(p.converted)
    p.lines.append(
        f"Changes {f['label']} in {table['label']} from {TYPE_WORDS.get(src, src)} to "
        f"{TYPE_WORDS[op.to]}."
    )
    if p.changed:
        p.lines.append(
            f"All {p.changed:,} values convert"
            + (f"; {emptied:,} written as '-' or 'n/a' become empty." if emptied else ".")
            + " The original values are kept with the change for undo."
        )
    if op.to == "date" and any(not date_readings(str(o))[2] for o, _n in p.converted.values()):
        p.lines.append(
            "Dates like 3/12/2026 are read "
            + (
                "day first (3 December)."
                if order_name == "day_first"
                else "month first (12 March)."
            )
        )
    shown = [(rid, o, n) for rid, (o, n) in p.converted.items() if str(o) != str(n)]
    names = _record_names(
        workspace, before, op.table, [rid for rid, _o, _n in shown[:MAX_EXAMPLES]]
    )
    new_field = {**new_def}
    for rid, old, new in shown[:MAX_EXAMPLES]:
        p.examples.append(
            {
                "table": table["label"],
                "record_id": rid,
                "record": names.get(rid, "(a record)"),
                "field": f["label"],
                "before": _shown(f, old),
                "after": _shown(new_field, new),
            }
        )
    p.forms.append(f"The {_one(table['label'])} form asks for {f['label']} as {TYPE_WORDS[op.to]}.")
    return p


def _record_names(workspace, doc, table_id: str, ids: list[str]) -> dict[str, str]:
    table = _table(doc, table_id)
    title = _title(table)
    out: dict[str, str] = {}
    if not ids:
        return out
    for rid, data in BusinessRecord.objects.filter(
        workspace=workspace, table_id=table_id, id__in=[UUID(i) for i in ids]
    ).values_list("id", "data"):
        name = (data or {}).get(title["id"]) if title else None
        out[str(rid)] = str(name) if not _empty(name) else "(a record)"
    return out


def _check_movable(workspace, before, table, fields: list[str], what: str) -> list[dict]:
    if len(set(fields)) != len(fields):
        raise ChangeError("A field is listed twice.")
    out = []
    for fid in fields:
        f = _field(table, fid)
        if f.get("type") == "reference":
            raise ChangeError(f"{f['label']} is a link, so it can't move.")
        if _worked_out(f):
            raise ChangeError(f"{f['label']} is worked out, so it can't move.")
        if f.get("display_role") == "title":
            raise ChangeError(f"{f['label']} names each {_one(table['label'])}, so it stays.")
        out.append(f)
    _refuse_if_used(workspace, before, set(fields), what)
    return out


def _conflicts(groups: dict[str, dict[str, list[Any]]]) -> list[tuple[str, str, list[Any]]]:
    """(group, field, values) where a group's records hold more than one value."""
    out = []
    for key, by_field in groups.items():
        for fid, values in by_field.items():
            distinct = list(dict.fromkeys(_norm(v) for v in values if not _empty(v)))
            if len(distinct) > 1:
                out.append((key, fid, list(dict.fromkeys(v for v in values if not _empty(v)))))
    return out


def _plan_move(workspace, before, op: MoveFields) -> Plan:
    table = _table(before, op.table)
    via = _field(table, op.via)
    if via.get("type") != "reference":
        raise ChangeError(f"{via['label']} isn't a link.")
    target_id = _link_target(before, op.table, op.via)
    target = _table(before, target_id)
    if op.via in op.fields:
        raise ChangeError("The link itself can't move.")
    moved = _check_movable(workspace, before, table, op.fields, "These fields")
    labels = {f["id"]: f["label"] for f in moved}
    rel = next(r for r in before["relationships"] if r["from_field"] == op.via)
    links = dict(
        RecordRelationship.objects.filter(
            workspace=workspace, relationship_id=rel["id"]
        ).values_list("from_record_id", "to_record_id")
    )
    rows = _rows(workspace, op.table, op.fields)
    groups: dict[str, dict[str, list[Any]]] = {}
    unlinked = 0
    for row in rows:
        values = {fid: row.data.get(fid) for fid in op.fields if not _empty(row.data.get(fid))}
        if not values:
            continue
        to = links.get(row.id)
        if to is None:
            unlinked += 1
            continue
        group = groups.setdefault(str(to), {})
        for fid, v in values.items():
            group.setdefault(fid, []).append(v)
    one = _one(table["label"])
    if unlinked:
        raise ChangeError(
            f"{unlinked:,} {table['label']} records have {', '.join(labels.values())} filled "
            f"in but no {via['label']}, so their values would have nowhere to go. Pick their "
            f"{via['label']} first."
        )
    clashes = _conflicts(groups)
    if clashes:
        names = _record_names(workspace, before, target_id, [k for k, _f, _v in clashes[:3]])
        key, fid, values = clashes[0]
        shown = " and ".join(f"'{v}'" for v in values[:3])
        raise ChangeError(
            f"{len(clashes):,} {target['label']} records have {one} records that disagree, "
            f"so the values can't move: {names.get(key, 'one')} has {labels[fid]} {shown}. "
            "Make them agree first."
        )
    p = Plan(touched=[op.table, target_id])
    for key, by_field in groups.items():
        p.groups[key] = {
            fid: next(v for v in vals if not _empty(v)) for fid, vals in by_field.items()
        }
    sources = sum(1 for r in rows if any(not _empty(r.data.get(fid)) for fid in op.fields))
    p.changed = sources + len(p.groups)
    names = ", ".join(labels.values())
    p.lines.append(
        f"Moves {names} from {table['label']} to {target['label']}: each "
        f"{_one(target['label'])} gets the value its {table['label'].lower()} have."
    )
    if p.groups:
        p.lines.append(
            f"{len(p.groups):,} {target['label']} records get their {names}; "
            f"{sources:,} {table['label']} records no longer hold them. The values are kept "
            "with the change for undo."
        )
    p.forms.append(f"The {one} form no longer asks for {names}.")
    p.forms.append(f"The {_one(target['label'])} form asks for {names}.")
    shown = _record_names(workspace, before, target_id, list(p.groups)[:MAX_EXAMPLES])
    for key in list(p.groups)[:MAX_EXAMPLES]:
        for fid, value in list(p.groups[key].items())[:1]:
            f = next(x for x in moved if x["id"] == fid)
            p.examples.append(
                {
                    "table": target["label"],
                    "record_id": key,
                    "record": shown.get(key, "(a record)"),
                    "field": f["label"],
                    "before": "(empty)",
                    "after": _shown(f, value),
                }
            )
    return p


def _plan_split(workspace, before, op: SplitTable) -> Plan:
    table = _table(before, op.table)
    if op.title not in op.fields:
        raise ChangeError("The field that names the new records must be one of those moving.")
    moved = _check_movable(workspace, before, table, op.fields, "These fields")
    title = next(f for f in moved if f["id"] == op.title)
    if title.get("type") != "text":
        raise ChangeError(f"{title['label']} must be text to name the new records.")
    labels = {f["id"]: f["label"] for f in moved}
    rows = _rows(workspace, op.table, op.fields)
    groups: dict[str, dict[str, list[Any]]] = {}
    spelling: dict[str, Counter] = {}
    nameless = 0
    p = Plan(touched=[op.table])
    for row in rows:
        values = {fid: row.data.get(fid) for fid in op.fields if not _empty(row.data.get(fid))}
        if not values:
            continue
        name = values.get(op.title)
        if _empty(name):
            nameless += 1
            continue
        key = _norm(name)
        spelling.setdefault(key, Counter())[str(name).strip()] += 1
        group = groups.setdefault(key, {})
        for fid, v in values.items():
            if fid != op.title:
                group.setdefault(fid, []).append(v)
        p.members[str(row.id)] = key
    if nameless:
        raise ChangeError(
            f"{nameless:,} {table['label']} records have some of {', '.join(labels.values())} "
            f"but no {title['label']}, so they can't be linked to a new record. Fill in their "
            f"{title['label']} first."
        )
    clashes = _conflicts(groups)
    if clashes:
        key, fid, values = clashes[0]
        shown = " and ".join(f"'{v}'" for v in values[:3])
        name = spelling[key].most_common(1)[0][0]
        raise ChangeError(
            f"{len(clashes):,} names have {table['label'].lower()} that disagree, so they "
            f"can't become one record each: {name} has {labels[fid]} {shown}. Make them "
            "agree first."
        )
    if not groups:
        raise ChangeError(f"No {table['label']} record has a {title['label']} to split off.")
    for key, by_field in groups.items():
        p.groups[key] = {
            op.title: spelling[key].most_common(1)[0][0],
            **{fid: next(v for v in vals if not _empty(v)) for fid, vals in by_field.items()},
        }
    p.changed = len(p.members) + len(p.groups)
    names = ", ".join(labels.values())
    link_label = op.link_label or title["label"]
    some = ", ".join(g[op.title] for g in list(p.groups.values())[:5])
    more = len(p.groups) - 5
    p.lines.append(
        f"Makes a new table, {op.label}, with {names} from {table['label']}: one record for "
        f"each of the {len(p.groups):,} different {title['label']} values ({some}"
        + (f" and {more} more)." if more > 0 else ").")
    )
    p.lines.append(
        f"Each of the {len(p.members):,} {table['label']} records with a {title['label']} is "
        f"linked to its {_one(op.label)} with a {link_label} field. The values are kept with "
        "the change for undo."
    )
    respelled = sum(1 for c in spelling.values() if len(c) > 1)
    if respelled:
        p.lines.append(
            f"{respelled:,} names were written more than one way; each becomes one record, "
            "spelled the way most records have it."
        )
    p.forms.append(f"The {_one(table['label'])} form lets you pick a {link_label}.")
    p.forms.append(f"A new {_one(op.label)} form with {names}.")
    return p


# --- Applying ------------------------------------------------------------------------------------


def apply(workspace, op: Any, p: Plan, before: dict[str, Any], user) -> dict[str, Any]:
    """Write the records for a change whose structure was just published. Returns what undo
    needs: the structure from before, and every value the change took out or replaced."""
    from apps.schema_registry import registry
    from apps.storage.store import get_record_store

    version = registry.get_active_version(workspace)
    undo: dict[str, Any] = {"op": op.op, "document": before}
    if isinstance(op, RetireField):
        table = _table(before, op.table)
        f = _field(table, op.field)
        if f.get("type") == "reference":
            rel = next(r for r in before["relationships"] if r.get("from_field") == op.field)
            links = RecordRelationship.objects.filter(
                workspace=workspace, relationship_id=rel["id"]
            )
            undo["links"] = {
                str(a): str(b) for a, b in links.values_list("from_record_id", "to_record_id")
            }
            links.delete()
        else:
            rows = _rows(workspace, op.table, [op.field])
            undo["values"] = {op.field: {str(r.id): r.data[op.field] for r in rows}}
            for row in rows:
                row.data = {k: v for k, v in row.data.items() if k != op.field}
            _save(rows, version)
            UniqueValue.objects.filter(
                workspace=workspace, table_id=op.table, field_id=op.field
            ).delete()
    elif isinstance(op, ChangeType):
        from . import convert

        rows = {str(r.id): r for r in _rows(workspace, op.table, [op.field])}
        changed = []
        for rid, (_old, new) in p.converted.items():
            row = rows.get(rid)
            if row is None:
                continue
            if _empty(new):
                row.data = {k: v for k, v in row.data.items() if k != op.field}
            else:
                row.data = {**row.data, op.field: new}
            changed.append(row)
        _save(changed, version)
        _rebuild_unique(workspace, op.table, op.field)
        mapping = {str(o): n for o, n in p.converted.values()}
        undo["values"] = {rid: old for rid, (old, _n) in p.converted.items()}
        undo["converted"] = {rid: new for rid, (_o, new) in p.converted.items()}
        undo["reports"] = convert.remap_reports(
            workspace, op.field, lambda v: mapping.get(str(v), v) if not isinstance(v, dict) else v
        )
    elif isinstance(op, MoveFields):
        rows = _rows(workspace, op.table, op.fields)
        undo["values"] = {
            fid: {str(r.id): r.data[fid] for r in rows if fid in r.data} for fid in op.fields
        }
        for row in rows:
            row.data = {k: v for k, v in row.data.items() if k not in op.fields}
        _save(rows, version)
        targets = BusinessRecord.objects.filter(
            workspace=workspace, id__in=[UUID(k) for k in p.groups]
        )
        written = []
        for row in targets:
            values = p.groups[str(row.id)]
            row.data = {**row.data, **{op.new_ids[fid]: v for fid, v in values.items()}}
            written.append(row)
        _save(written, version)
        undo["written"] = {
            str(r.id): {op.new_ids[fid]: v for fid, v in p.groups[str(r.id)].items()}
            for r in written
        }
        for fid in op.fields:
            UniqueValue.objects.filter(
                workspace=workspace, table_id=op.table, field_id=fid
            ).delete()
    elif isinstance(op, SplitTable):
        store = get_record_store(workspace)
        rows = _rows(workspace, op.table, op.fields)
        undo["values"] = {
            fid: {str(r.id): r.data[fid] for r in rows if fid in r.data} for fid in op.fields
        }
        created: dict[str, str] = {}
        for key, values in p.groups.items():
            rec = store.create(
                op.table_id, {op.new_ids[fid]: v for fid, v in values.items()}, actor=user
            )
            created[key] = str(rec.id)
        rel = store.schema.relationships_by_id[op.relationship_id]
        links = []
        for row in rows:
            row.data = {k: v for k, v in row.data.items() if k not in op.fields}
            key = p.members.get(str(row.id))
            if key is not None:
                links.append(store._link(op.table, row.id, rel, UUID(created[key])))
        _save(rows, version)
        RecordRelationship.objects.bulk_create(links, batch_size=1000)
        for fid in op.fields:
            UniqueValue.objects.filter(
                workspace=workspace, table_id=op.table, field_id=fid
            ).delete()
        undo["created"] = list(created.values())
        undo["linked"] = sorted(p.members)
    return undo


def _rebuild_unique(workspace, table_id: str, field_id: str) -> None:
    from apps.storage.store import get_record_store
    from apps.storage.values import unique_key

    UniqueValue.objects.filter(workspace=workspace, table_id=table_id, field_id=field_id).delete()
    store = get_record_store(workspace)
    f = store.schema.table(table_id).field_by_id(field_id)
    if f is None or not f.unique:
        return
    UniqueValue.objects.bulk_create(
        [
            UniqueValue(
                workspace=workspace,
                table_id=table_id,
                field_id=field_id,
                value_key=unique_key(f, data[field_id]),
                record_id=rid,
            )
            for rid, data in BusinessRecord.objects.filter(
                workspace=workspace, table_id=table_id, data__has_key=field_id
            ).values_list("id", "data")
            if not _empty(data.get(field_id))
        ],
        batch_size=1000,
    )


# --- Undoing ---------------------------------------------------------------------------------


def blockers(proposal, op: Any) -> list[str]:
    """Why this restructuring can't be undone now, in plain words."""
    from apps.reports.models import Report
    from apps.schema_registry import registry

    workspace = proposal.workspace
    undo = (proposal.undo or {}).get("restructure", {})
    reasons: list[str] = []
    current = registry.get_active_version(workspace)
    now = registry.to_document(current) if current is not None else {}
    for key in registry.ENVELOPE_KEYS:
        if key != "spec_version":
            now.pop(key, None)
    if json.dumps(now, sort_keys=True) != json.dumps(undo.get("after"), sort_keys=True):
        reasons.append(
            "The structure has changed since. Undo the later changes first, newest first."
        )
    before = undo.get("document") or {}
    if isinstance(op, ChangeType):
        table = _table(before, op.table)
        f = _field(table, op.field)
        order = DateOrder(op.date_order or "day_first")
        converted = undo.get("converted", {})
        stuck = 0
        for row in _rows(workspace, op.table, [op.field]):
            value = row.data.get(op.field)
            if str(row.id) in converted and _same(value, converted[str(row.id)]):
                continue
            back = kind(f) in ALLOWED.get(op.to, set())
            retyped = _retyped(f, op.to, workspace.currency)
            if not back or not _convert(retyped, kind(f), value, order)[0]:
                stuck += 1
        if stuck:
            reasons.append(
                f"{stuck:,} {f['label']} values typed since can't go back to {TYPE_WORDS[kind(f)]}."
            )
    elif isinstance(op, MoveFields):
        new = set(op.new_ids.values())
        for report in Report.objects.filter(workspace=workspace):
            if any(i in json.dumps([report.query, report.date_field]) for i in new):
                reasons.append(f"The report {report.title} uses a moved field.")
        written = undo.get("written", {})
        edited = 0
        for rid, data in BusinessRecord.objects.filter(
            workspace=workspace, id__in=[UUID(k) for k in written]
        ).values_list("id", "data"):
            if any(not _same(data.get(k), v) for k, v in written[str(rid)].items()):
                edited += 1
        target_id = _link_target(before, op.table, op.via)
        typed = (
            BusinessRecord.objects.filter(workspace=workspace, table_id=target_id)
            .exclude(id__in=[UUID(k) for k in written])
            .filter(data__has_any_keys=list(new))
            .count()
        )
        if edited or typed:
            label = _table(before, target_id)["label"]
            reasons.append(
                f"{edited + typed:,} {label} records have the moved values changed since."
            )
    elif isinstance(op, SplitTable):
        ids = {op.table_id, op.field_id, op.relationship_id, *op.new_ids.values()}
        for report in Report.objects.filter(workspace=workspace):
            if any(i in json.dumps([report.query, report.date_field]) for i in ids):
                reasons.append(f"The report {report.title} uses {op.label}.")
        created = set(undo.get("created", []))
        rows = BusinessRecord.objects.filter(workspace=workspace, table_id=op.table_id)
        added = rows.exclude(id__in=[UUID(i) for i in created]).count()
        if added:
            reasons.append(f"{added:,} records have been added to {op.label} since.")
        edited = rows.filter(version__gt=1).count()
        if edited:
            reasons.append(f"{edited:,} {op.label} records have been edited since.")
        linked = set(undo.get("linked", []))
        moved = {
            str(a)
            for a, b in RecordRelationship.objects.filter(
                workspace=workspace, relationship_id=op.relationship_id
            ).values_list("from_record_id", "to_record_id")
        }
        if moved - linked or len(moved & linked) != len(linked):
            reasons.append(f"Records have been linked to {op.label} differently since.")
    return list(dict.fromkeys(reasons))


def _same(a: Any, b: Any) -> bool:
    if _empty(a) and _empty(b):
        return True
    return str(a) == str(b)


@transaction.atomic
def undo(proposal, op: Any, user) -> int:
    """Put the structure from before back, then the values. Returns values kept as edited."""
    from apps.schema_registry import registry

    from . import convert

    workspace = proposal.workspace
    info = (proposal.undo or {}).get("restructure", {})
    before = info["document"]
    kept = 0
    if isinstance(op, SplitTable):
        RecordRelationship.objects.filter(
            workspace=workspace, relationship_id=op.relationship_id
        ).delete()
        RecordRelationship.objects.filter(
            workspace=workspace, to_record_id__in=[UUID(i) for i in info.get("created", [])]
        ).delete()
        UniqueValue.objects.filter(workspace=workspace, table_id=op.table_id).delete()
        BusinessRecord.objects.filter(workspace=workspace, table_id=op.table_id).delete()
    if isinstance(op, MoveFields):
        new = set(op.new_ids.values())
        target_id = _link_target(before, op.table, op.via)
        rows = list(
            BusinessRecord.objects.filter(
                workspace=workspace, table_id=target_id, data__has_any_keys=list(new)
            )
        )
        for row in rows:
            row.data = {k: v for k, v in row.data.items() if k not in new}
        version = registry.get_active_version(workspace)
        _save(rows, version)
        for fid in new:
            UniqueValue.objects.filter(
                workspace=workspace, table_id=target_id, field_id=fid
            ).delete()
    draft = registry.create_draft(workspace, before, created_by=user)
    registry.publish(draft, published_by=user)
    version = registry.get_active_version(workspace)
    if isinstance(op, RetireField | MoveFields | SplitTable):
        values: dict[str, dict[str, Any]] = info.get("values", {})
        wanted = {rid for by_record in values.values() for rid in by_record}
        rows = list(
            BusinessRecord.objects.filter(
                workspace=workspace, table_id=op.table, id__in=[UUID(i) for i in wanted]
            )
        )
        for row in rows:
            restored = {
                fid: by_record[str(row.id)]
                for fid, by_record in values.items()
                if str(row.id) in by_record
            }
            row.data = {**row.data, **restored}
        _save(rows, version)
        for fid in values:
            _rebuild_unique(workspace, op.table, fid)
        if info.get("links"):
            from apps.storage.store import get_record_store

            store = get_record_store(workspace)
            rel = next(r for r in store.schema.ssd.relationships if r.from_field == op.field)
            existing = set(
                BusinessRecord.objects.filter(
                    workspace=workspace,
                    id__in=[UUID(i) for pair in info["links"].items() for i in pair],
                ).values_list("id", flat=True)
            )
            RecordRelationship.objects.bulk_create(
                [
                    store._link(op.table, UUID(a), rel, UUID(b))
                    for a, b in info["links"].items()
                    if UUID(a) in existing and UUID(b) in existing
                ],
                batch_size=1000,
            )
    elif isinstance(op, ChangeType):
        table = _table(before, op.table)
        f = _field(table, op.field)
        order = DateOrder(op.date_order or "day_first")
        originals = info.get("values", {})
        converted = info.get("converted", {})
        rows = _rows(workspace, op.table, [op.field])
        rows += list(
            BusinessRecord.objects.filter(
                workspace=workspace,
                table_id=op.table,
                id__in=[UUID(i) for i in originals],
            ).exclude(data__has_key=op.field)
        )
        retyped = _retyped(f, op.to, workspace.currency)
        changed = []
        for row in rows:
            rid = str(row.id)
            value = row.data.get(op.field)
            if rid in originals and _same(value, converted.get(rid)):
                row.data = {**row.data, op.field: originals[rid]}
            elif _empty(value):
                continue
            else:
                kept += 1
                _ok, back = _convert(retyped, kind(f), value, order)
                row.data = {**row.data, op.field: back}
            changed.append(row)
        _save(changed, version)
        _rebuild_unique(workspace, op.table, op.field)
        convert.restore_reports(workspace, info.get("reports", {}))
    return kept
