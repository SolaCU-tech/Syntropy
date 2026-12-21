"""Propose, approve, decline, set aside and undo changes (spec sections 8 and 19).

Approving runs, in one transaction: a check that the structure hasn't moved since the
proposal was made, the structure operations as a new published version, then the record
writes through the record store (so every value is validated and every edit is in Activity).
If anything fails, nothing is kept and the proposal is marked Failed with the reason.

Undo publishes another version without what the change added and puts back the values a
data fix replaced. It is refused, with the reason, once something depends on the change: a
report or worked-out rule that uses a new field, records typed into a new table or field,
or a value edited since.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.audit.log import record
from apps.reports.models import Report
from apps.schema_registry import registry
from apps.schema_registry.ssd import SSDValidationError
from apps.storage.models import BusinessRecord, RecordRelationship
from apps.storage.store import get_record_store

from . import convert, restructure
from . import impact as impact_mod
from .models import ChangeProposal
from .operations import (
    CONVERSIONS,
    RESTRUCTURE_OPS,
    STRUCTURE_OPS,
    AddChoice,
    AddField,
    AddLink,
    AddReport,
    AddTable,
    ChangeError,
    ConvertToChoice,
    ConvertToLink,
    MergeRecords,
    SetValues,
    added_ids,
    apply_structure,
    assign_ids,
    dump,
    parse,
    remove_structure,
)

logger = logging.getLogger("syntropy.changes")

LATER_DAYS = 7


class StaleProposal(ChangeError):
    """The structure moved since the proposal was made; its preview was worked out again."""


def _document(workspace) -> tuple[Any, dict[str, Any]]:
    version = registry.get_active_version(workspace)
    if version is None:
        raise ChangeError("This workspace doesn't have a published structure yet.")
    document = registry.to_document(version)
    for key in registry.ENVELOPE_KEYS:
        if key != "spec_version":
            document.pop(key, None)
    return version, document


def _check(workspace, doc: dict[str, Any], ops: list[Any]) -> dict[str, Any]:
    """The document after the change, refused if it isn't a valid structure."""
    if any(isinstance(op, RESTRUCTURE_OPS) for op in ops) and len(ops) > 1:
        raise ChangeError("A change that moves or removes what is there is made on its own.")
    after = apply_structure(doc, ops, currency=workspace.currency)
    try:
        registry.validate_document(after)
    except SSDValidationError as exc:
        op = _restructuring(ops)
        if op is not None:
            restructure.plan(workspace, doc, op)  # raises the reason in plain words, if it can
        message = exc.errors[0]["message"] if exc.errors else str(exc)
        raise ChangeError(f"This change would leave the structure invalid: {message}") from None
    tables = {t["id"]: t for t in after["tables"]}
    if not any(isinstance(op, STRUCTURE_OPS) for op in ops):
        _check_reports(workspace, ops)
    for op in ops:
        if isinstance(op, MergeRecords):
            if op.table not in tables:
                raise ChangeError("A table this change needs no longer exists.")
            if op.keep in op.merge:
                raise ChangeError("A record can't be merged into itself.")
        if isinstance(op, SetValues):
            table = tables.get(op.table)
            if table is None:
                raise ChangeError("A table this change needs no longer exists.")
            fields = {f["id"]: f for f in table["fields"]}
            for c in op.changes:
                field = fields.get(c.field)
                if field is None:
                    raise ChangeError(f"A field of {table['label']} this change needs is gone.")
                if field.get("balance") or (field.get("rule") or {}).get("kind") not in (
                    None,
                    "fill",
                ):
                    raise ChangeError(f"{field['label']} is worked out, so it can't be set.")
    return after


def propose(
    workspace,
    *,
    kind: str,
    title: str,
    operations: list[dict[str, Any]],
    explanation: str = "",
    evidence: list[str] | None = None,
    source: str = "manual",
    dedupe_key: str = "",
) -> ChangeProposal | None:
    """Make a proposal, with its preview, waiting for approval.

    Returns None when the same suggestion (``dedupe_key``) is already open or was declined.
    """
    if dedupe_key:
        seen = ChangeProposal.objects.filter(workspace=workspace, dedupe_key=dedupe_key)
        if seen.filter(status__in=[*ChangeProposal.OPEN, ChangeProposal.Status.DECLINED]).exists():
            return None
    ops = assign_ids(parse(operations))
    version, doc = _document(workspace)
    after = _check(workspace, doc, ops)
    preview = impact_mod.preview(workspace, doc, after, ops)
    return ChangeProposal.objects.create(
        workspace=workspace,
        kind=kind,
        source=source,
        title=title[:160],
        explanation=explanation,
        evidence=evidence or [],
        operations=dump(ops),
        impact=preview,
        risk=impact_mod.risk(preview),
        base_version=version,
        dedupe_key=dedupe_key[:200],
    )


def refresh(proposal: ChangeProposal) -> ChangeProposal:
    """Work the preview out again against the current structure."""
    ops = parse(proposal.operations)
    version, doc = _document(proposal.workspace)
    after = _check(proposal.workspace, doc, ops)
    proposal.impact = impact_mod.preview(proposal.workspace, doc, after, ops)
    proposal.risk = impact_mod.risk(proposal.impact)
    proposal.operations = dump(ops)
    proposal.base_version = version
    proposal.save(update_fields=["impact", "risk", "operations", "base_version", "updated_at"])
    return proposal


def wake_later(workspace) -> int:
    """Proposals set aside for later come back once their time is up."""
    return ChangeProposal.objects.filter(
        workspace=workspace,
        status=ChangeProposal.Status.LATER,
        later_until__lte=timezone.now(),
    ).update(status=ChangeProposal.Status.PENDING, later_until=None)


def _require_open(proposal: ChangeProposal) -> None:
    if proposal.status not in ChangeProposal.OPEN:
        raise ChangeError(f"This change is {proposal.get_status_display().lower()} already.")


def decline(proposal: ChangeProposal, user) -> ChangeProposal:
    _require_open(proposal)
    proposal.status = ChangeProposal.Status.DECLINED
    proposal.decided_by, proposal.decided_at = user, timezone.now()
    with transaction.atomic():
        proposal.save()
        record(
            proposal.workspace,
            "change_declined",
            f"Declined the suggestion: {proposal.title}",
            actor=user,
            data={"proposal": str(proposal.id)},
        )
    return proposal


def later(proposal: ChangeProposal, user) -> ChangeProposal:
    _require_open(proposal)
    proposal.status = ChangeProposal.Status.LATER
    proposal.later_until = timezone.now() + timedelta(days=LATER_DAYS)
    proposal.save(update_fields=["status", "later_until", "updated_at"])
    return proposal


# --- Approving --------------------------------------------------------------------------------


def approve(proposal: ChangeProposal, user) -> ChangeProposal:
    """Apply the change. Raises StaleProposal (preview redone) or ChangeError (marked Failed)."""
    _require_open(proposal)
    workspace = proposal.workspace
    current = registry.get_active_version(workspace)
    if current is None or current.pk != proposal.base_version_id:
        refresh(proposal)
        raise StaleProposal(
            "The structure changed since this was suggested. Check the updated preview and "
            "approve again."
        )
    proposal.status = ChangeProposal.Status.APPLYING
    proposal.save(update_fields=["status", "updated_at"])
    try:
        with transaction.atomic():
            undo = _apply(proposal, user)
            proposal.status = ChangeProposal.Status.APPLIED
            proposal.undo = undo
            proposal.decided_by = user
            proposal.decided_at = proposal.applied_at = timezone.now()
            proposal.applied_version = registry.get_active_version(workspace)
            proposal.error = ""
            proposal.save()
            record(
                workspace,
                "change_applied",
                f"Approved: {proposal.title}",
                actor=user,
                data={"proposal": str(proposal.id), "lines": proposal.impact.get("lines", [])},
            )
    except Exception as exc:
        message = str(exc) if isinstance(exc, ChangeError) else _plain(exc)
        logger.warning("Change %s failed: %s", proposal.pk, exc)
        proposal.status = ChangeProposal.Status.FAILED
        proposal.error = message
        proposal.save(update_fields=["status", "error", "updated_at"])
        record(
            workspace,
            "change_failed",
            f"Couldn't apply: {proposal.title}",
            actor=user,
            data={"proposal": str(proposal.id), "error": message},
        )
        raise ChangeError(message) from exc
    return proposal


def _check_reports(workspace, ops: list[Any]) -> None:
    from apps.query.compiler import QueryError
    from apps.reports.services import check_definition

    for op in ops:
        if isinstance(op, AddReport):
            try:
                check_definition(workspace, op.query, op.date_field)
            except (QueryError, ValueError) as exc:
                raise ChangeError(f"The report {op.title} can't run: {exc}") from None


def _add_report(workspace, op: AddReport, user) -> str:
    from apps.reports.services import PERIODS
    from apps.storage.schema import active_schema

    report = Report.objects.create(
        id=op.report_id,
        workspace=workspace,
        title=op.title,
        description=op.description,
        query=op.query,
        date_field=op.date_field,
        default_period=op.default_period if op.default_period in PERIODS else "all",
        chart=op.chart,
        schema_version=active_schema(workspace).version.number,
        created_by=user,
    )
    return str(report.id)


def _plain(exc: Exception) -> str:
    message = getattr(exc, "message", None)
    if isinstance(message, str) and message:
        return message
    return "Something went wrong while applying this change; nothing was changed."


def _restructuring(ops: list[Any]) -> Any:
    return next((op for op in ops if isinstance(op, RESTRUCTURE_OPS)), None)


def _apply(proposal: ChangeProposal, user) -> dict[str, Any]:
    workspace = proposal.workspace
    ops = parse(proposal.operations)
    op = _restructuring(ops)
    if op is not None:
        _version, doc = _document(workspace)
        plan = restructure.plan(workspace, doc, op)  # against the records as they are now
        after = _check(workspace, doc, ops)
        try:
            draft = registry.create_draft(workspace, after, created_by=user)
            registry.publish(draft, published_by=user)
        except SSDValidationError as exc:
            raise ChangeError(exc.errors[0]["message"] if exc.errors else str(exc)) from None
        undo = restructure.apply(workspace, op, plan, doc, user)
        undo["after"] = _document(workspace)[1]
        return {"restructure": undo}
    structure = [op for op in ops if isinstance(op, STRUCTURE_OPS)]
    originals: dict[str, dict[str, Any]] = {}
    if structure:
        _version, doc = _document(workspace)
        for op in ops:
            if isinstance(op, CONVERSIONS):
                table = next(t for t in doc["tables"] if t["id"] == op.table)
                originals[op.field] = next(f for f in table["fields"] if f["id"] == op.field)
        after = _check(workspace, doc, ops)
        try:
            draft = registry.create_draft(workspace, after, created_by=user)
            registry.publish(draft, published_by=user)
        except SSDValidationError as exc:
            raise ChangeError(exc.errors[0]["message"] if exc.errors else str(exc)) from None
        proposal.operations = dump(ops)  # choice keys are settled now
    store = get_record_store(workspace)  # sees the new version
    filled: dict[str, list[str]] = {}
    replaced: list[dict[str, Any]] = []
    merged: list[dict[str, Any]] = []
    converted: list[dict[str, Any]] = []
    reports: list[str] = []
    for op in ops:
        if isinstance(op, ConvertToChoice):
            converted.append({**convert.apply_choice(store, op), "original": originals[op.field]})
        elif isinstance(op, ConvertToLink):
            converted.append(
                {**convert.apply_link(store, op, user), "original": originals[op.field]}
            )
        if isinstance(op, AddField | AddLink) and op.fill:
            field_id = op.field.field_id if isinstance(op, AddField) else op.field_id
            for rid, value in op.fill.items():
                if _write(store, op.table, rid, field_id, None, value, user):
                    filled.setdefault(field_id, []).append(rid)
        elif isinstance(op, SetValues):
            for c in op.changes:
                if _write(store, op.table, c.record, c.field, c.before, c.after, user):
                    replaced.append(
                        {
                            "table": op.table,
                            "record": c.record,
                            "field": c.field,
                            "before": c.before,
                            "after": c.after,
                        }
                    )
        elif isinstance(op, MergeRecords):
            merged.append(_merge(store, op, user))
        elif isinstance(op, AddReport):
            reports.append(_add_report(workspace, op, user))
    return {
        "filled": filled,
        "replaced": replaced,
        "merged": merged,
        "converted": converted,
        "reports": reports,
    }


def _merge(store, op: MergeRecords, user) -> dict[str, Any]:
    from apps.storage.errors import RecordNotFound

    try:
        store.get(op.table, op.keep)
    except RecordNotFound:
        raise ChangeError("The record to keep was deleted since this was suggested.") from None
    schema = store.schema
    incoming = {r.id: r for r in schema.ssd.relationships if r.to_table == op.table}
    gone = set(op.merge)
    snapshots: list[dict[str, Any]] = []
    moved: list[dict[str, Any]] = []
    for mid in op.merge:
        row = store.queryset(op.table).filter(id=mid).first()
        if row is None:
            continue
        outgoing = {
            schema.relationships_by_id[link.relationship_id].from_field: str(link.to_record_id)
            for link in RecordRelationship.objects.filter(
                workspace=store.workspace, from_record_id=row.id
            )
            if link.relationship_id in schema.relationships_by_id
        }
        links_in = RecordRelationship.objects.filter(
            workspace=store.workspace, to_record_id=row.id, relationship_id__in=list(incoming)
        ).exclude(from_record_id__in=[row.id, *gone])
        for link in list(links_in):
            rel = incoming[link.relationship_id]
            source = store.get(rel.from_table, link.from_record_id)
            store.update(
                rel.from_table,
                link.from_record_id,
                {rel.from_field: op.keep},
                expected_version=source.version,
                actor=user,
            )
            moved.append(
                {
                    "table": rel.from_table,
                    "record": str(link.from_record_id),
                    "field": rel.from_field,
                    "from": str(row.id),
                }
            )
        snapshots.append(
            {
                "id": str(row.id),
                "data": row.data,
                "links": outgoing,
                "created_by": row.created_by_id,
                "created_at": row.created_at.isoformat(),
            }
        )
        store.delete(op.table, row.id, actor=user)
    filled = {}
    for fid, value in op.values.items():
        if _write(store, op.table, op.keep, fid, None, value, user):
            filled[fid] = value
    if not snapshots:
        raise ChangeError("The records to merge were deleted since this was suggested.")
    return {
        "table": op.table,
        "keep": op.keep,
        "records": snapshots,
        "moved": moved,
        "filled": filled,
    }


def _write(store, table_id: str, record_id: str, field_id: str, expect, value, user) -> bool:
    """Write one value if the record still holds ``expect``. False if it was edited since."""
    from apps.storage.errors import RecordNotFound

    try:
        current = store.get(table_id, record_id)
    except RecordNotFound:
        return False
    if not _same(current.values.get(field_id), expect):
        return False
    store.update(
        table_id, record_id, {field_id: value}, expected_version=current.version, actor=user
    )
    return True


def _same(a: Any, b: Any) -> bool:
    if a in (None, "") and b in (None, ""):
        return True
    return str(a) == str(b)


# --- Undoing ----------------------------------------------------------------------------------


def blockers(proposal: ChangeProposal) -> list[str]:
    """Why this change can't be undone now, in plain words (empty: it can)."""
    if proposal.status != ChangeProposal.Status.APPLIED:
        return ["Only an applied change can be undone."]
    workspace = proposal.workspace
    ops = parse(proposal.operations)
    op = _restructuring(ops)
    if op is not None:
        return restructure.blockers(proposal, op)
    added = added_ids(ops)
    filled = {f: set(ids) for f, ids in (proposal.undo or {}).get("filled", {}).items()}
    _version, doc = _document(workspace)
    reasons: list[str] = []
    ids = added["tables"] | added["fields"] | added["relationships"]

    if ids:
        for report in Report.objects.filter(workspace=workspace):
            text = json.dumps([report.query, report.date_field])
            if any(i in text for i in ids):
                reasons.append(f"The report {report.title} uses it.")
        rest = remove_structure(doc, ops)
        rest_text = json.dumps(rest)
        for i in sorted(ids):
            if i in rest_text:
                reasons.append("Another field or link uses it now.")
                break

    for table_id in added["tables"]:
        count = BusinessRecord.objects.filter(workspace=workspace, table_id=table_id).count()
        if count:
            label = next((t["label"] for t in doc["tables"] if t["id"] == table_id), "")
            reasons.append(f"{count:,} records have been added to {label}.")

    store = get_record_store(workspace)
    fills = {
        op.field.field_id if isinstance(op, AddField) else op.field_id: op.fill
        for op in ops
        if isinstance(op, AddField | AddLink)
    }
    for op in ops:
        if isinstance(op, AddField):
            fid = op.field.field_id
            typed = (
                BusinessRecord.objects.filter(
                    workspace=workspace, table_id=op.table, data__has_key=fid
                )
                .exclude(id__in=list(filled.get(fid, ())))
                .count()
            )
            edited = _edited_since(store, op.table, fid, filled.get(fid, set()), fills[fid])
            if typed or edited:
                reasons.append(f"{typed + edited:,} records have a {op.field.label} entered since.")
        elif isinstance(op, AddLink):
            typed = (
                RecordRelationship.objects.filter(
                    workspace=workspace, relationship_id=op.relationship_id
                )
                .exclude(from_record_id__in=list(filled.get(op.field_id, ())))
                .count()
            )
            edited = _edited_since(
                store, op.table, op.field_id, filled.get(op.field_id, set()), fills[op.field_id]
            )
            if typed or edited:
                reasons.append(f"{typed + edited:,} records have a {op.label} picked since.")
        elif isinstance(op, AddChoice):
            used = BusinessRecord.objects.filter(
                workspace=workspace, table_id=op.table, **{f"data__{op.field}": op.option_key}
            ).count()
            if used:
                reasons.append(f"{used:,} records use the choice {op.label}.")
    for item in (proposal.undo or {}).get("merged", []):
        if not store.queryset(item["table"]).filter(id=item["keep"]).exists():
            reasons.append("The record that was kept has been deleted since.")
    applied = proposal.applied_at
    for report in Report.objects.filter(
        workspace=workspace, id__in=(proposal.undo or {}).get("reports", [])
    ):
        if applied and report.updated_at > applied + timedelta(seconds=5):
            reasons.append(
                f"The report {report.title} was changed since; delete it from Reports instead."
            )
    return list(dict.fromkeys(reasons))


def _edited_since(store, table_id, field_id, record_ids, fill) -> int:
    if not record_ids:
        return 0
    rows = list(store.queryset(table_id).filter(id__in=list(record_ids)))
    return sum(
        1
        for r in store.hydrate(table_id, rows)
        if not _same(r.values.get(field_id), fill.get(str(r.id)))
    )


def undo(proposal: ChangeProposal, user) -> ChangeProposal:
    reasons = blockers(proposal)
    if reasons:
        raise ChangeError("This change can't be undone now. " + " ".join(reasons))
    workspace = proposal.workspace
    ops = parse(proposal.operations)
    kept = 0
    op = _restructuring(ops)
    with transaction.atomic():
        if op is not None:
            kept = restructure.undo(proposal, op, user)
            ops = []
        store = get_record_store(workspace)
        for item in reversed((proposal.undo or {}).get("replaced", [])):
            if not _write(
                store,
                item["table"],
                item["record"],
                item["field"],
                item["after"],
                item["before"],
                user,
            ):
                kept += 1
        for item in reversed((proposal.undo or {}).get("merged", [])):
            kept += _unmerge(store, item, user)
        Report.objects.filter(
            workspace=workspace, id__in=(proposal.undo or {}).get("reports", [])
        ).delete()
        structure = [op for op in ops if isinstance(op, STRUCTURE_OPS)]
        if structure:
            _version, doc = _document(workspace)
            added = added_ids(ops)
            converted = (proposal.undo or {}).get("converted", [])
            labels = _choice_labels(doc, converted)
            link_texts = {
                item["field"]: convert.undo_link_links(store, item)
                for item in converted
                if item["op"] == "convert_to_link"
            }
            _strip_values(workspace, ops)
            RecordRelationship.objects.filter(
                workspace=workspace, relationship_id__in=list(added["relationships"])
            ).delete()
            rest = remove_structure(doc, ops)
            for item in converted:
                table = next(t for t in rest["tables"] if t["id"] == item["table"])
                table["fields"] = [
                    item["original"] if f["id"] == item["field"] else f for f in table["fields"]
                ]
            draft = registry.create_draft(workspace, rest, created_by=user)
            registry.publish(draft, published_by=user)
            store = get_record_store(workspace)
            for item in converted:
                convert.restore_reports(workspace, item.get("reports", {}))
                if item["op"] == "convert_to_choice":
                    convert.undo_choice(store, item, labels.get(item["field"], {}))
                else:
                    convert.undo_link_values(store, item, link_texts[item["field"]], user)
        proposal.status = ChangeProposal.Status.UNDONE
        proposal.undone_at = timezone.now()
        proposal.save(update_fields=["status", "undone_at", "updated_at"])
        record(
            workspace,
            "change_undone",
            f"Undid: {proposal.title}"
            + (f" ({kept} values edited since were kept)" if kept else ""),
            actor=user,
            data={"proposal": str(proposal.id), "kept": kept},
        )
    return proposal


def _unmerge(store, item: dict[str, Any], user) -> int:
    """Put merged records back and move their links back. Returns values kept as edited."""
    kept = 0
    for fid, value in item.get("filled", {}).items():
        if not _write(store, item["table"], item["keep"], fid, value, None, user):
            kept += 1
    for snap in item["records"]:
        store.restore(
            item["table"],
            snap["id"],
            snap["data"],
            snap["links"],
            created_by_id=snap.get("created_by"),
            actor=user,
        )
    for link in item["moved"]:
        if not _write(
            store, link["table"], link["record"], link["field"], item["keep"], link["from"], user
        ):
            kept += 1
    return kept


def _choice_labels(doc: dict[str, Any], converted: list[dict[str, Any]]) -> dict[str, dict]:
    out: dict[str, dict[str, str]] = {}
    for item in converted:
        if item["op"] != "convert_to_choice":
            continue
        table = next(t for t in doc["tables"] if t["id"] == item["table"])
        field = next(f for f in table["fields"] if f["id"] == item["field"])
        out[item["field"]] = {o["key"]: o["label"] for o in field.get("options", [])}
    return out


def _strip_values(workspace, ops: list[Any]) -> None:
    """Take the values of removed fields out of the records (only what the change filled)."""
    now = timezone.now()
    for op in ops:
        if not isinstance(op, AddField):
            continue
        fid = op.field.field_id
        rows = list(
            BusinessRecord.objects.filter(workspace=workspace, table_id=op.table, data__has_key=fid)
        )
        for row in rows:
            row.data = {k: v for k, v in row.data.items() if k != fid}
            row.version += 1
            row.updated_at = now
        BusinessRecord.objects.bulk_update(rows, ["data", "version", "updated_at"], batch_size=500)
    for op in ops:
        if isinstance(op, AddTable):
            BusinessRecord.objects.filter(workspace=workspace, table_id=op.table_id).delete()
