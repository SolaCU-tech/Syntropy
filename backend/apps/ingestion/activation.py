"""Activation: publish the reviewed design and import the records (spec sections 7 and 17).

Only the owner or an admin activates (section 5). ``start_activation`` checks the review is
finished and queues a background job; ``run_activation`` does the work:

1. Re-run mapping with the owner's decisions: the same code the review screen showed, so
   what is imported is exactly what they reviewed (FR-08).
2. In one transaction: publish the draft, import every table through the record store,
   flag records with an unresolved uncertainty as Needs check, record each record's source
   rows, check the counts and money totals in the database against the reconciliation,
   and mark the workspace Active. Any failure rolls all of it back.

Record IDs are derived from the job and the record's place in the source, so a retried job
can't create a second copy: the import either already committed (and the job sees the
workspace is Active) or never happened.
"""

import logging
import uuid
from decimal import Decimal
from typing import Any

from django.db import connection, transaction
from django.db.models import Count
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.schema_registry import registry
from apps.storage.errors import ImportValidationError, StorageError
from apps.storage.models import BusinessRecord, RecordFlag, RecordOrigin
from apps.storage.store import get_record_store
from apps.tenancy.models import Workspace

from .mapping import MUST, MappingResult, show_money
from .models import ActivationStatus, GenerationJob, ReviewItem

logger = logging.getLogger("syntropy.activation")

_IN_FLIGHT = (ActivationStatus.QUEUED, ActivationStatus.RUNNING)


class ActivationFailed(Exception):
    """A problem the owner can understand; the message is shown to them."""


def open_decisions(job: GenerationJob) -> int:
    return job.review_items.filter(
        current=True, status=ReviewItem.Status.OPEN, severity=MUST
    ).count()


def start_activation(workspace: Workspace, user) -> GenerationJob:
    """Queue activation for the reviewed build. Pressing twice returns the same job."""
    with transaction.atomic():
        job = (
            GenerationJob.objects.select_for_update()
            .filter(workspace=workspace, status=GenerationJob.Status.READY)
            .order_by("-created_at")
            .first()
        )
        if job is None:
            raise ValidationError({"non_field": ["There's nothing to activate yet."]})
        if job.activation_status in _IN_FLIGHT:
            return job
        if workspace.status != Workspace.Status.SETUP:
            raise ValidationError({"non_field": ["This workspace is already active."]})
        must = open_decisions(job)
        if must:
            raise ValidationError(
                {
                    "non_field": [
                        f"{must} thing{'s' if must != 1 else ''} still need"
                        f"{'s' if must == 1 else ''} your decision before you can start."
                    ]
                }
            )
        job.activation_status = ActivationStatus.QUEUED
        job.activation_error = ""
        job.activated_by = user
        job.save(update_fields=["activation_status", "activation_error", "activated_by"])
        enqueue(job)
    return job


def enqueue(job: GenerationJob) -> None:
    from .tasks import run_activation

    args = (str(job.workspace_id), str(job.id))

    def send() -> None:
        try:
            run_activation.delay(*args)
        except Exception:
            logger.exception("Couldn't queue activation; running it now")
            run_activation.apply(args=args)

    transaction.on_commit(send)


def run_activation(job: GenerationJob) -> GenerationJob:
    from .services import load_sources, refresh_mapping

    with transaction.atomic():
        job = GenerationJob.objects.select_for_update().select_related("workspace").get(pk=job.pk)
        if job.activation_status not in _IN_FLIGHT:
            return job
        job.activation_status = ActivationStatus.RUNNING
        job.save(update_fields=["activation_status"])

    try:
        sources = load_sources(job)
        # Bring the review up to date in its own transaction first, so a new question (a
        # newer check, or a changed file) is saved and shown in the review, not rolled
        # back with a failed activation (which would fail the same way every time).
        with transaction.atomic():
            locked = GenerationJob.objects.select_for_update().get(pk=job.pk)
            refresh_mapping(locked, sources=sources)
        must = open_decisions(locked)
        if must:
            raise ActivationFailed(
                f"{must} new question{'s' if must != 1 else ''} came up in your review. "
                "Reload the review, answer "
                f"{'them' if must != 1 else 'it'}, then activate."
            )
        with transaction.atomic():
            workspace = Workspace.objects.select_for_update().get(pk=job.workspace_id)
            job = GenerationJob.objects.select_for_update().get(pk=job.pk)
            if workspace.status != Workspace.Status.SETUP:
                # Already activated (a retried job after a commit): nothing to do.
                job.activation_status = ActivationStatus.DONE
                job.save(update_fields=["activation_status"])
                return job
            result = refresh_mapping(job, sources=sources)
            if result is None:
                raise ActivationFailed("This build has no design to activate.")
            if open_decisions(job):
                raise ActivationFailed(
                    "Something changed in your files or decisions. Check the review again, "
                    "then activate."
                )
            report = _import(job, workspace, result)
            workspace.status = Workspace.Status.ACTIVE
            workspace.save(update_fields=["status"])
            job.activation_status = ActivationStatus.DONE
            job.activation_report = report
            job.activated_at = timezone.now()
            job.save(update_fields=["activation_status", "activation_report", "activated_at"])
            _notify(job, report)
            from apps.audit.log import record

            total = sum(report["tables"].values())
            record(
                workspace,
                "activated",
                f"Activated the workspace and imported {total:,} records",
                actor=job.activated_by,
                data={"tables": report["tables"], "flagged": report.get("flagged", 0)},
            )
    except (ActivationFailed, StorageError, registry.RegistryError) as exc:
        message = _explain(exc, job)
        logger.warning("Activation failed", extra={"error_code": type(exc).__name__})
        GenerationJob.objects.filter(pk=job.pk).update(
            activation_status=ActivationStatus.FAILED, activation_error=message[:500]
        )
        job.refresh_from_db()
    except Exception:
        logger.exception("Activation failed unexpectedly")
        GenerationJob.objects.filter(pk=job.pk).update(
            activation_status=ActivationStatus.FAILED,
            activation_error="Something went wrong while bringing in your records. "
            "Nothing was changed. Please try again.",
        )
        job.refresh_from_db()
    if job.activation_status == ActivationStatus.DONE and job.activated_at:
        _first_insights(job)
    return job


def _first_insights(job: GenerationJob) -> None:
    """The owner lands on Home with the first insight cards there (spec section 16). The
    records are committed by now; a failure here only waits for the nightly refresh."""
    from apps.insights.services import refresh

    try:
        refresh(Workspace.objects.get(pk=job.workspace_id))
    except Exception:
        logger.exception("First insight refresh failed; the nightly refresh will retry")


def record_id(job: GenerationJob, table_id: str, key: str) -> uuid.UUID:
    return uuid.uuid5(job.id, f"{table_id}|{key}")


def write_records(
    job: GenerationJob, workspace: Workspace, result: MappingResult
) -> tuple[Any, dict[str, list[str]]]:
    """Publish the draft and import every staged record (inside the caller's transaction).

    Returns the record store and each table's record keys, in import order. Activation
    keeps what this writes; the review's trial run (``reconcile``) rolls it back."""
    registry.publish(job.draft, published_by=job.activated_by)
    store = get_record_store(workspace)
    ssd = store.schema.ssd
    target_table = {r.from_field: r.to_table for r in ssd.relationships}

    batches = []
    keys: dict[str, list[str]] = {}
    for table in ssd.tables:
        staged = result.tables.get(table.id)
        if staged is None or not staged.records:
            continue
        rows, ids = [], []
        for key, record in staged.records.items():
            values = dict(record.values)
            for field_id, target_key in record.links.items():
                values[field_id] = str(record_id(job, target_table[field_id], target_key))
            rows.append(values)
            ids.append(record_id(job, table.id, key))
        batches.append((table.id, rows, ids))
        keys[table.id] = list(staged.records)
    store.import_tables(
        batches, actor=job.activated_by, counted_before=sorted(result.counted_before)
    )
    return store, keys


def _import(job: GenerationJob, workspace: Workspace, result: MappingResult) -> dict[str, Any]:
    store, keys = write_records(job, workspace, result)
    ssd = store.schema.ssd

    flags, origins = [], []
    for table_id, table_keys in keys.items():
        staged = result.tables[table_id]
        source = job.plan.get(table_id) or {}
        for key in table_keys:
            record = staged.records[key]
            rid = record_id(job, table_id, key)
            if record.needs_check:
                flags.append(
                    RecordFlag(
                        workspace=workspace,
                        table_id=table_id,
                        record_id=rid,
                        reasons=record.check_reasons[:20]
                        or ["Something in this row couldn't be read during import."],
                    )
                )
            if record.source_rows and source.get("source_file"):
                origins.append(
                    RecordOrigin(
                        workspace=workspace,
                        table_id=table_id,
                        record_id=rid,
                        source_file=source["source_file"][:255],
                        source_sheet=(source.get("source_sheet") or "")[:255],
                        source_rows=sorted(set(record.source_rows))[:500],
                    )
                )
    RecordFlag.objects.bulk_create(flags, batch_size=1000)
    RecordOrigin.objects.bulk_create(origins, batch_size=1000)

    counts = _check_import(workspace, result)

    # Starter reports from the structure, so Home has something on day one (spec s.17).
    from apps.reports.starters import create_starter_reports

    reports = create_starter_reports(
        workspace, ssd, version=store.schema.version.number, user=job.activated_by
    )
    return {
        "reports": reports,
        "tables": counts,
        "flagged": len(flags),
        "reconciliation": result.reconciliation,
    }


def _check_import(workspace: Workspace, result: MappingResult) -> dict[str, int]:
    """Read back from the database and compare with what mapping reconciled (FR-08).

    Wrong totals cost owners real money, so a mismatch here undoes the whole import."""
    counts = dict(
        BusinessRecord.objects.filter(workspace=workspace)
        .values_list("table_id")
        .annotate(n=Count("id"))
        .values_list("table_id", "n")
    )
    for table_id, staged in result.tables.items():
        if counts.get(table_id, 0) != len(staged.records):
            raise ActivationFailed(
                "The number of records saved didn't match your files, so nothing was saved. "
                "Please try again."
            )
    for entry in result.reconciliation:
        if entry.get("kind") != "total":
            continue
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COALESCE(SUM((data ->> %s)::numeric), 0) FROM business_records "
                "WHERE workspace_id = %s AND table_id = %s",
                [entry["field_id"], workspace.pk, entry["table_id"]],
            )
            saved = cursor.fetchone()[0]
        if Decimal(saved) != Decimal(entry["imported"]):
            raise ActivationFailed(
                f"{entry['label']} came to {show_money(saved, entry.get('currency'))} after "
                f"saving instead of {show_money(entry['imported'], entry.get('currency'))}, "
                "so nothing was saved. Please try again."
            )
    return {k: int(v) for k, v in counts.items()}


def _explain(exc: Exception, job: GenerationJob) -> str:
    if isinstance(exc, ImportValidationError):
        table = None
        if job.draft_id and exc.table_id:
            table = registry.to_ssd(job.draft).table_by_id(exc.table_id)
        label = table.label if table else "a table"
        # Name fields by their labels, never their IDs, and leave out the batch's row
        # numbers ("Same value as row 0"), which don't match the owner's file.
        problems: dict[str, str] = {}
        for fields in exc.row_errors.values():
            for field_id, messages in fields.items():
                f = table.field_by_id(field_id) if table else None
                name = f.label if f else "A value"
                text = " ".join(messages)
                if "Same value as row" in text or "already has this value" in text:
                    text = (
                        "the same value appears more than once, but it must be different "
                        "for each record."
                    )
                problems.setdefault(name, text)
        detail = " ".join(f"{name}: {text}" for name, text in list(problems.items())[:3])
        count = len(exc.row_errors)
        return (
            f"{count} record{'s' if count != 1 else ''} in {label} couldn't be saved, so "
            f"nothing was imported. {detail}"
        ).strip()
    if isinstance(exc, StorageError):
        return f"{exc.message} Nothing was imported."
    return str(exc)


def _notify(job: GenerationJob, report: dict[str, Any]) -> None:
    from apps.notifications.models import Notification

    user = job.activated_by
    if user is None:
        return
    total = sum(report["tables"].values())
    body = f"{total:,} record{'s' if total != 1 else ''} brought in."
    if report["flagged"]:
        body += f" {report['flagged']:,} need a check."
    Notification.objects.create(
        user=user,
        workspace=job.workspace,
        kind="workspace_active",
        title=f"{job.workspace.name} is ready to use",
        body=body,
        link=f"/w/{job.workspace.slug}/home",
    )
