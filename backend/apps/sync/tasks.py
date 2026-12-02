"""Scheduled checks for offline sync (Phase 3.5)."""

import logging
from datetime import timedelta

from celery import shared_task
from django.db.models import Count
from django.utils import timezone

from .models import SyncOperation

logger = logging.getLogger("syntropy.jobs")


@shared_task(name="syntropy.sync.watch_batches")
def watch_sync_batches(window_minutes: int = 15) -> dict[str, int]:
    """Every 15 minutes: summarise recent sync outcomes and warn when rejections spike.

    The spec plans "retries for stuck sync batches". In the design built in Phase 3 a batch
    can't get stuck on the server: each operation and its idempotency record commit in one
    transaction inside the request, so an operation either happened (and a retry replays its
    stored outcome) or didn't (and the device retries it). Retrying belongs to the device's
    sync queue, which already backs off and retries. What the server can usefully do is
    watch for trouble, which this job does.
    """
    since = timezone.now() - timedelta(minutes=window_minutes)
    counts = dict(
        SyncOperation.objects.filter(created_at__gte=since)
        .values_list("status")
        .annotate(n=Count("id"))
        .values_list("status", "n")
    )
    total = sum(counts.values())
    problems = counts.get(SyncOperation.Status.REJECTED, 0) + counts.get(
        SyncOperation.Status.SCHEMA_CHANGED, 0
    )
    level = logging.WARNING if total >= 20 and problems / total > 0.25 else logging.INFO
    logger.log(
        level,
        "Sync activity in the last %s minutes: %s operations, %s rejected or outdated",
        window_minutes,
        total,
        problems,
        extra={"sync_counts": counts},
    )
    return {"total": total, "problems": problems}
