"""Refresh, list, dismiss and snooze insight cards."""

from __future__ import annotations

import logging
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from apps.query.engine import workspace_today
from apps.storage.errors import StorageError
from apps.storage.schema import active_schema
from apps.tenancy.models import Workspace

from .detectors import Context, detect
from .models import Insight
from .phrase import phrase

logger = logging.getLogger("syntropy.insights")

KEEP_DISMISSED_DAYS = 90


def context(workspace: Workspace, today: date | None = None) -> Context | None:
    try:
        schema = active_schema(workspace)
    except StorageError:
        return None
    return Context(workspace, schema.ssd, today or workspace_today(workspace))


def refresh(workspace: Workspace, today: date | None = None) -> list[Insight]:
    """Run every detector and store what they find. A card whose finding still holds keeps
    its dismissal or snooze; cards whose finding has gone are removed."""
    ctx = context(workspace, today)
    if ctx is None:
        return []
    findings = detect(ctx)
    phrased = {f.key: phrase(workspace, f) for f in findings}
    with transaction.atomic():
        existing = {
            i.key: i for i in Insight.objects.select_for_update().filter(workspace=workspace)
        }
        keep = set()
        for f in findings:
            sentence, by_ai = phrased[f.key]
            fields = {
                "kind": f.kind,
                "score": f.score,
                "title": f.title[:120],
                "template": f.template,
                "values": f.values,
                "sentence": sentence,
                "phrased": by_ai,
                "numbers": f.numbers,
                "headline": f.headline,
                "query": f.query,
                "link": f.link,
                "chart": f.chart,
                "why": f.why,
            }
            card = existing.get(f.key)
            if card is None:
                card = Insight.objects.create(workspace=workspace, key=f.key, **fields)
            else:
                for name, value in fields.items():
                    setattr(card, name, value)
                card.save()
            keep.add(f.key)
        old = timezone.now() - timedelta(days=KEEP_DISMISSED_DAYS)
        gone = Insight.objects.filter(workspace=workspace).exclude(key__in=keep)
        # A dismissed card is kept a while, so the same finding doesn't come straight back.
        gone.filter(dismissed_at__isnull=True).delete()
        gone.filter(dismissed_at__lt=old).delete()
    logger.info("Insights refreshed", extra={"workspace_id": str(workspace.id), "cards": len(keep)})
    return visible(workspace)


def visible(workspace: Workspace) -> list[Insight]:
    now = timezone.now()
    return list(
        Insight.objects.filter(workspace=workspace, dismissed_at__isnull=True).exclude(
            snoozed_until__gt=now
        )
    )


def dismiss(card: Insight, user) -> Insight:
    card.dismissed_at = timezone.now()
    card.dismissed_by = user
    card.save(update_fields=["dismissed_at", "dismissed_by", "updated_at"])
    return card


def snooze(card: Insight, days: int) -> Insight:
    card.snoozed_until = timezone.now() + timedelta(days=days)
    card.save(update_fields=["snoozed_until", "updated_at"])
    return card
