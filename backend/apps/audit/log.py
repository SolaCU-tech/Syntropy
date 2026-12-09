"""Write audit events. Call inside the transaction of the change being recorded."""

from __future__ import annotations

import logging
from typing import Any

from .models import AuditEvent

logger = logging.getLogger("syntropy.audit")

MAX_CHANGED_FIELDS = 30


def record(
    workspace,
    kind: str,
    summary: str,
    *,
    actor=None,
    table_id: str = "",
    record_id=None,
    data: dict[str, Any] | None = None,
) -> AuditEvent:
    actor = actor if getattr(actor, "is_authenticated", False) else None
    return AuditEvent.objects.create(
        workspace=workspace,
        actor=actor,
        kind=kind,
        summary=summary[:300],
        table_id=table_id or "",
        record_id=record_id,
        data=data or {},
    )


def changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[Any]]:
    """{field_id: [old, new]} for the fields that changed."""
    out: dict[str, list[Any]] = {}
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            out[key] = [before.get(key), after.get(key)]
            if len(out) >= MAX_CHANGED_FIELDS:
                break
    return out
