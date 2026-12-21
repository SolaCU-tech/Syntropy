"""Turning a text field into a list of choices or a link, and back (step 4 suggestions).

The structure is changed first (a new published version); then every record's value is
rewritten in bulk inside the same transaction: the text becomes the choice's key, or a link
to the record with that name. The original text of each record is kept for undo, so undo
writes exactly what was there before, unless the record has been changed since, in which
case it gets the text of its current choice or linked record.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils import timezone

from apps.storage.models import BusinessRecord, RecordRelationship

from .operations import ChangeError, ConvertToChoice, ConvertToLink


def norm(text: Any) -> str:
    from .quality import norm as quality_norm

    return quality_norm(text)


def _title_id(store, table_id: str) -> str | None:
    table = store.schema.ssd.table_by_id(table_id)
    return next((f.id for f in table.fields if f.display_role == "title"), None) if table else None


def names_index(store, table_id: str) -> dict[str, str]:
    """Record names compared without case or extra spaces -> record ID (unique names only)."""
    title = _title_id(store, table_id)
    if title is None:
        return {}
    seen: dict[str, str] = {}
    repeated: set[str] = set()
    for rid, data in store.queryset(table_id).values_list("id", "data"):
        name = (data or {}).get(title)
        if name in (None, ""):
            continue
        key = norm(name)
        if key in seen:
            repeated.add(key)
        seen[key] = str(rid)
    return {k: v for k, v in seen.items() if k not in repeated}


def apply_choice(store, op: ConvertToChoice) -> dict[str, Any]:
    rows = list(
        BusinessRecord.objects.filter(
            workspace=store.workspace, table_id=op.table, data__has_key=op.field
        )
    )
    originals: dict[str, str] = {}
    now = timezone.now()
    for row in rows:
        text = row.data.get(op.field)
        if text in (None, ""):
            row.data = {k: v for k, v in row.data.items() if k != op.field}
        else:
            key = op.mapping.get(norm(text))
            if key is None:
                raise ChangeError(
                    f"'{text}' was typed since this was suggested and isn't one of the choices. "
                    "Check your data again for an updated suggestion."
                )
            originals[str(row.id)] = text
            row.data = {**row.data, op.field: key}
        row.version += 1
        row.updated_at = now
    BusinessRecord.objects.bulk_update(rows, ["data", "version", "updated_at"], batch_size=500)
    reports = remap_reports(
        store.workspace,
        op.field,
        lambda v: op.mapping.get(norm(v), v) if isinstance(v, str) else v,
    )
    return {
        "op": "convert_to_choice",
        "table": op.table,
        "field": op.field,
        "values": originals,
        "reports": reports,
    }


def apply_link(store, op: ConvertToLink, user) -> dict[str, Any]:
    title = _title_id(store, op.to_table)
    if title is None:
        raise ChangeError("The table to link to has no name field.")
    created = []
    for new in op.create:
        store.create(op.to_table, {title: new.name}, record_id=UUID(new.id), actor=user)
        created.append(new.id)
    index = names_index(store, op.to_table)
    rel = store.schema.relationships_by_id[op.relationship_id]
    rows = list(
        BusinessRecord.objects.filter(
            workspace=store.workspace, table_id=op.table, data__has_key=op.field
        )
    )
    originals: dict[str, str] = {}
    links = []
    now = timezone.now()
    for row in rows:
        text = row.data.get(op.field)
        row.data = {k: v for k, v in row.data.items() if k != op.field}
        row.version += 1
        row.updated_at = now
        if text in (None, ""):
            continue
        target = index.get(norm(text))
        if target is None:
            raise ChangeError(
                f"No {store.schema.table(op.to_table).label} record is called '{text}'. "
                "Check your data again for an updated suggestion."
            )
        originals[str(row.id)] = text
        links.append(store._link(op.table, row.id, rel, UUID(target)))
    BusinessRecord.objects.bulk_update(rows, ["data", "version", "updated_at"], batch_size=500)
    RecordRelationship.objects.bulk_create(links, batch_size=1000)
    reports = remap_reports(
        store.workspace,
        op.field,
        lambda v: index.get(norm(v), v) if isinstance(v, str) else v,
    )
    return {
        "reports": reports,
        "op": "convert_to_link",
        "table": op.table,
        "field": op.field,
        "to_table": op.to_table,
        "relationship_id": op.relationship_id,
        "values": originals,
        "created": created,
    }


def undo_choice(store, item: dict[str, Any], labels: dict[str, str]) -> None:
    """Write text back. ``labels``: choice key -> label, from before undo."""
    rows = list(
        BusinessRecord.objects.filter(
            workspace=store.workspace, table_id=item["table"], data__has_key=item["field"]
        )
    )
    now = timezone.now()
    for row in rows:
        key = row.data.get(item["field"])
        original = item["values"].get(str(row.id))
        label = labels.get(key, key)
        text = original if original is not None and norm(original) == norm(label) else label
        row.data = {**row.data, item["field"]: text}
        row.version += 1
        row.updated_at = now
    BusinessRecord.objects.bulk_update(rows, ["data", "version", "updated_at"], batch_size=500)


def undo_link_links(store, item: dict[str, Any]) -> dict[str, str]:
    """Take the links away (before the structure loses the link); returns record -> text."""
    title = _title_id(store, item["to_table"])
    links = list(
        RecordRelationship.objects.filter(
            workspace=store.workspace, relationship_id=item["relationship_id"]
        ).values_list("from_record_id", "to_record_id")
    )
    names = {
        str(rid): (data or {}).get(title)
        for rid, data in BusinessRecord.objects.filter(
            workspace=store.workspace, id__in=[t for _f, t in links]
        ).values_list("id", "data")
    }
    texts: dict[str, str] = {}
    for source, target in links:
        name = names.get(str(target))
        original = item["values"].get(str(source))
        texts[str(source)] = (
            original
            if original is not None and name is not None and norm(original) == norm(name)
            else (name or original or "")
        )
    RecordRelationship.objects.filter(
        workspace=store.workspace, relationship_id=item["relationship_id"]
    ).delete()
    return texts


def undo_link_values(store, item: dict[str, Any], texts: dict[str, str], user) -> None:
    """Once the field is text again: write the names back, remove records added for it."""
    rows = list(
        BusinessRecord.objects.filter(
            workspace=store.workspace, table_id=item["table"], id__in=list(texts)
        )
    )
    now = timezone.now()
    for row in rows:
        text = texts.get(str(row.id))
        if text:
            row.data = {**row.data, item["field"]: text}
            row.version += 1
            row.updated_at = now
    BusinessRecord.objects.bulk_update(rows, ["data", "version", "updated_at"], batch_size=500)
    for rid in item.get("created", []):
        used = RecordRelationship.objects.filter(
            workspace=store.workspace, to_record_id=rid
        ).exists()
        if not used and store.queryset(item["to_table"]).filter(id=rid).exists():
            store.delete(item["to_table"], rid, actor=user)


# --- Reports that filter on the field -----------------------------------------------------------

VALUE_OPS = {"eq", "neq", "in", "not_in"}


def _remap(node: Any, field: str, fn) -> tuple[Any, bool]:
    """Rewrite condition values on ``field`` anywhere in a query; returns (new, changed)."""
    if isinstance(node, list):
        out, changed = [], False
        for item in node:
            new, c = _remap(item, field, fn)
            out.append(new)
            changed = changed or c
        return out, changed
    if not isinstance(node, dict):
        return node, False
    out, changed = {}, False
    for key, value in node.items():
        new, c = _remap(value, field, fn)
        out[key] = new
        changed = changed or c
    if out.get("field") == field and out.get("op") in VALUE_OPS and "value" in out:
        value = out["value"]
        mapped = [fn(v) for v in value] if isinstance(value, list) else fn(value)
        if mapped != value:
            out["value"] = mapped
            changed = True
    return out, changed


def remap_reports(workspace, field: str, fn) -> dict[str, Any]:
    """Point reports' filters on ``field`` at the new values. Returns {report ID: old query}.

    Raises ChangeError naming any report that can't run after the change, so a change never
    leaves a report silently broken (spec section 8)."""
    from apps.query.compiler import QueryError
    from apps.reports.models import Report
    from apps.reports.services import check_definition

    before: dict[str, Any] = {}
    for report in Report.objects.filter(workspace=workspace):
        query, changed = _remap(report.query, field, fn)
        if changed:
            before[str(report.id)] = report.query
            report.query = query
            report.save(update_fields=["query", "updated_at"])
        if field in str(report.query) or field in str(report.date_field):
            try:
                check_definition(workspace, report.query, report.date_field)
            except QueryError:
                raise ChangeError(
                    f"The report {report.title} couldn't run after this change, so nothing "
                    "was changed."
                ) from None
    return before


def restore_reports(workspace, before: dict[str, Any]) -> None:
    from apps.reports.models import Report

    for report in Report.objects.filter(workspace=workspace, id__in=list(before)):
        report.query = before[str(report.id)]
        report.save(update_fields=["query", "updated_at"])
