"""The standing scheduled jobs (Phase 3.5). Schedules are in ``schedules.py``."""

import logging
import time
from datetime import timedelta

from celery import shared_task
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.utils import timezone

from apps.tenancy.models import Workspace

from .jobs import workspace_job

logger = logging.getLogger("syntropy.jobs")

HEARTBEAT_KEY = "ops:heartbeat"


@shared_task(name="syntropy.ops.heartbeat")
def heartbeat() -> float:
    """Runs every minute. Its timestamp proves the whole chain works: the scheduler queued
    it, Redis carried it and a worker ran it. The readiness check reads it back."""
    now = time.time()
    cache.set(HEARTBEAT_KEY, now, timeout=60 * 60)
    logger.info("Heartbeat")
    return now


@shared_task(name="syntropy.ops.cleanup")
def cleanup() -> dict[str, int]:
    """Nightly clean-up of data nobody needs any more."""
    from apps.notifications.models import EmailLog

    removed = {}
    expired = Session.objects.filter(expire_date__lt=timezone.now())
    removed["expired_sessions"] = expired.delete()[0]
    # Delivery logs are for troubleshooting, not history: keep 90 days.
    old_logs = EmailLog.objects.filter(created_at__lt=timezone.now() - timedelta(days=90))
    removed["old_email_logs"] = old_logs.delete()[0]
    # Phase 4 adds uploads and onboarding drafts; their expiry rules plug in here:
    # expired uploads after 30 days, onboarding drafts untouched for 30 days.
    removed["expired_uploads"] = 0
    removed["abandoned_onboarding_drafts"] = 0
    logger.info("Clean-up finished", extra={"removed": removed})
    return removed


@shared_task(name="syntropy.insights.refresh_all")
def refresh_all_insights() -> int:
    """Nightly: queue one insight refresh per active workspace. Each job carries only the
    workspace ID and revalidates it when it runs."""
    ids = list(
        Workspace.objects.filter(status=Workspace.Status.ACTIVE).values_list("id", flat=True)
    )
    for workspace_id in ids:
        refresh_workspace_insights.delay(str(workspace_id))
    logger.info("Queued insight refresh", extra={"workspaces": len(ids)})
    return len(ids)


@workspace_job("syntropy.insights.refresh_workspace")
def refresh_workspace_insights(workspace: Workspace) -> dict[str, object]:
    """The nightly insight-refresh slot. Phase 5 fills it with the insight detectors; until
    then it only proves the per-workspace job path works."""
    logger.info("Insight refresh: no detectors yet (Phase 5)")
    return {"workspace_id": str(workspace.id), "insights": 0}
