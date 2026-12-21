"""Reports by email (Phase 7 step 6): a saved report sent on a schedule.

Each owner or admin can ask for a report every morning (for yesterday), every Monday (for
last week) or on the 1st (for last month). An hourly job sends what is due from
DIGEST_HOUR in the workspace's time zone. The email has the report's totals, its first rows
and every row as a CSV attachment. Running it is the same saved query as on screen: no AI.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from apps.tenancy.models import Role, Workspace

from .models import ReportSchedule
from .services import run_report, window

logger = logging.getLogger("syntropy.reports")

SHOWN_ROWS = 20
PERIODS = {"daily": "yesterday", "weekly": "last_week", "monthly": "last_month"}
LABELS = {"daily": "Yesterday", "weekly": "Last week", "monthly": "Last month"}
WHEN = {"daily": "every morning", "weekly": "every Monday", "monthly": "on the 1st of each month"}


def _local(workspace: Workspace, now: datetime | None) -> datetime:
    return (now or timezone.now()).astimezone(ZoneInfo(workspace.timezone))


def period_start(schedule: ReportSchedule, now: datetime | None = None) -> date | None:
    """The start of the period due now, or None when it isn't time yet."""
    local = _local(schedule.report.workspace, now)
    if local.hour < settings.DIGEST_HOUR:
        return None
    if schedule.frequency == "weekly" and local.weekday() != 0:
        return None
    if schedule.frequency == "monthly" and local.day != 1:
        return None
    return window(PERIODS[schedule.frequency], local.date()).start


def allowed(schedule: ReportSchedule) -> bool:
    m = schedule.membership
    return (
        m.workspace_id == schedule.report.workspace_id
        and m.role in (Role.OWNER, Role.ADMIN)
        and bool(m.user.email)
        and m.user.is_active
    )


def send(schedule: ReportSchedule, now: datetime | None = None, *, force: bool = False) -> bool:
    """Send the report for the period that's due. False when not due, sent already, or the
    member may no longer have it."""
    from apps.exports.cells import result_cell
    from apps.exports.pdf import period_line
    from apps.exports.tables import rows_csv
    from apps.exports.views import _fields, _totals
    from apps.notifications.email import render, send_rendered

    report = schedule.report
    workspace = report.workspace
    if not allowed(schedule):
        return False
    local = _local(workspace, now)
    start = period_start(schedule, now)
    if start is None and not force:
        return False
    start = start or window(PERIODS[schedule.frequency], local.date()).start
    claimed = ReportSchedule.objects.filter(pk=schedule.pk)
    if not force:
        claimed = claimed.filter(Q(last_sent_for__isnull=True) | ~Q(last_sent_for=start))
    if claimed.update(last_sent_for=start) != 1:
        return False
    run = run_report(
        report,
        period=PERIODS[schedule.frequency] if report.date_field else None,
        today=local.date(),
    )
    result = run.result.as_dict()
    columns = result["columns"]
    fields = _fields(workspace, columns)
    tz = workspace.timezone

    def cells(row, pretty: bool) -> list[str]:
        return [
            result_cell(c, row.get(c["key"]), tz=tz, field=fields[i], pretty=pretty)
            for i, c in enumerate(columns)
        ]

    period = run.period.as_dict() if report.date_field else None
    when = period_line(period) if period else "All time, as of " + local.date().isoformat()
    user = schedule.membership.user
    context = {
        "first_name": user.first_name or "",
        "workspace_name": workspace.name,
        "title": report.title,
        "description": report.description,
        "period": f"{LABELS[schedule.frequency]}, {when}" if period else when,
        "totals": [{"label": label, "value": value} for label, value in _totals(run, workspace)],
        "headings": [c["label"] for c in columns],
        "rows": [cells(r, True) for r in result["rows"][:SHOWN_ROWS]],
        "more": max(len(result["rows"]) - SHOWN_ROWS, 0),
        "truncated": result["truncated"],
        "report_url": f"{settings.FRONTEND_URL}/w/{workspace.slug}/reports/{report.id}",
        "frequency": WHEN[schedule.frequency],
    }
    stamp = period["start"] if period and period.get("start") else local.date().isoformat()
    name = f"{slugify(report.title) or 'report'}-{stamp}.csv"
    body = rows_csv(columns, (cells(r, False) for r in result["rows"]))
    send_rendered(
        "report_email",
        user.email,
        render("report_email", context),
        workspace=workspace,
        user=user,
        attachments=[(name, body, "text/csv")],
    )
    logger.info(
        "Report emailed",
        extra={"workspace_id": str(workspace.id), "report_id": str(report.id)},
    )
    return True


def send_due(now: datetime | None = None) -> int:
    """Every report email due now, across workspaces. Returns how many were sent."""
    sent = 0
    schedules = ReportSchedule.objects.filter(
        report__workspace__status=Workspace.Status.ACTIVE
    ).select_related("report__workspace", "membership__user")
    for schedule in schedules:
        try:
            sent += send(schedule, now)
        except Exception:
            logger.exception("Report email failed", extra={"schedule_id": str(schedule.pk)})
    return sent
