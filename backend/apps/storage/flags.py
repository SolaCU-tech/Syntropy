"""Needs check flags and record origins (spec section 17, "Uncertainty after activation")."""

from collections.abc import Iterable
from uuid import UUID

from django.db.models import Count, Exists, OuterRef, QuerySet
from django.utils import timezone

from apps.tenancy.models import Workspace

from .models import BusinessRecord, RecordFlag, RecordOrigin


def open_flags(workspace: Workspace) -> QuerySet[RecordFlag]:
    return RecordFlag.objects.filter(workspace=workspace, resolved_at__isnull=True)


def flagged_ids(workspace: Workspace, record_ids: Iterable[UUID]) -> set[UUID]:
    ids = list(record_ids)
    if not ids:
        return set()
    return set(open_flags(workspace).filter(record_id__in=ids).values_list("record_id", flat=True))


def only_flagged(workspace: Workspace, qs: QuerySet[BusinessRecord]) -> QuerySet[BusinessRecord]:
    """The table view's Needs check filter."""
    return qs.filter(Exists(open_flags(workspace).filter(record_id=OuterRef("id"))))


def flag_counts(workspace: Workspace) -> dict[str, int]:
    return dict(
        open_flags(workspace)
        .values_list("table_id")
        .annotate(n=Count("id"))
        .values_list("table_id", "n")
    )


def record_flags(workspace: Workspace, record_id: UUID) -> list[RecordFlag]:
    return list(open_flags(workspace).filter(record_id=record_id))


def record_origin(workspace: Workspace, record_id: UUID) -> RecordOrigin | None:
    return RecordOrigin.objects.filter(workspace=workspace, record_id=record_id).first()


def resolve_flags(workspace: Workspace, record_id: UUID, user) -> int:
    """ "Mark as checked": closes every open flag on the record."""
    return (
        open_flags(workspace)
        .filter(record_id=record_id)
        .update(resolved_at=timezone.now(), resolved_by=user)
    )


def flag_changes(workspace: Workspace, table_id: str, record_id: UUID, reasons: list[str]) -> None:
    """Mark filled-in values someone typed over (ADR-32): one open flag, reasons appended."""
    if not reasons:
        return
    flag = (
        open_flags(workspace)
        .select_for_update()
        .filter(record_id=record_id, kind=RecordFlag.Kind.CHANGED_BY_HAND)
        .first()
    )
    if flag is None:
        RecordFlag.objects.create(
            workspace=workspace,
            table_id=table_id,
            record_id=record_id,
            kind=RecordFlag.Kind.CHANGED_BY_HAND,
            reasons=reasons,
        )
        return
    flag.reasons = [*flag.reasons, *[r for r in reasons if r not in flag.reasons]][-20:]
    flag.save(update_fields=["reasons"])
