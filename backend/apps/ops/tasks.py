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
    from apps.changes.reportideas import forget_old

    # Ask questions are kept 90 days, for report ideas (apps/changes/reportideas.py).
    removed["old_ask_questions"] = forget_old()
    from apps.tenancy.deletion import purge_expired

    # Deleted workspaces are purged once they can no longer be restored.
    removed["purged_workspaces"] = purge_expired()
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
    """The nightly insight refresh: run the detectors and store the cards (spec section 10)."""
    from apps.insights.services import refresh

    cards = refresh(workspace)
    return {"workspace_id": str(workspace.id), "insights": len(cards)}


@shared_task(name="syntropy.changes.suggest_all")
def suggest_all() -> int:
    """Nightly: queue one data check per active workspace (Suggestions, spec section 19)."""
    ids = list(
        Workspace.objects.filter(status=Workspace.Status.ACTIVE).values_list("id", flat=True)
    )
    for workspace_id in ids:
        suggest_workspace.delay(str(workspace_id))
    return len(ids)


@workspace_job("syntropy.changes.suggest_workspace")
def suggest_workspace(workspace: Workspace) -> dict[str, object]:
    """Check one workspace's data and add the fixes it finds to its Suggestions feed."""
    from apps.changes import arrange, quality, reportideas
    from apps.changes.engine import wake_later

    woke = wake_later(workspace)
    made = (
        quality.suggest(workspace)
        + arrange.suggest(workspace, ai=True)
        + reportideas.suggest(workspace)
    )
    return {"workspace_id": str(workspace.id), "suggestions": len(made), "back": woke}


@shared_task(
    name="syntropy.ops.backup", autoretry_for=(Exception,), retry_backoff=300, max_retries=3
)
def backup() -> str:
    """Nightly database backup (apps.ops.backups)."""
    from .backups import make_backup

    return make_backup().name


@shared_task(name="syntropy.digest.send_due")
def send_due_digests() -> int:
    """Hourly: queue the weekly digest for every workspace where it's now Monday morning."""
    from apps.notifications.digest import due

    queued = 0
    for workspace in Workspace.objects.filter(status=Workspace.Status.ACTIVE):
        if due(workspace):
            send_workspace_digest.delay(str(workspace.id))
            queued += 1
    return queued


@shared_task(name="syntropy.reports.send_due")
def send_due_reports() -> int:
    """Hourly: email the reports members asked for, where their time has come."""
    from apps.reports.emails import send_due

    return send_due()


@workspace_job("syntropy.digest.send_workspace")
def send_workspace_digest(workspace: Workspace) -> dict[str, object]:
    from apps.notifications.digest import send_digest

    return {"workspace_id": str(workspace.id), "sent": send_digest(workspace)}
