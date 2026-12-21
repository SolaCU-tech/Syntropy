"""The weekly digest email (Phase 7, step 2).

Monday mornings, in the workspace's own time zone, each owner and admin who hasn't turned it
off gets last week in one email: sales against the week before, expenses, unusual days, who
owes you, what's running low and suggestions waiting for approval. Every number is computed
here with the same queries as Home (ADR-23); no AI is involved. A week with nothing to say
sends nothing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.tenancy.models import Membership, Role, Workspace

logger = logging.getLogger("syntropy.email")

MAX_LISTED = 3


def last_week(today: date) -> tuple[date, date]:
    """Monday to Sunday of the week before ``today``'s week (end exclusive)."""
    start = today - timedelta(days=today.weekday() + 7)
    return start, start + timedelta(days=7)


def week_label(start: date) -> str:
    end = start + timedelta(days=6)
    if start.month == end.month:
        return f"{start.day}–{end.day} {end:%b %Y}"
    return f"{start.day} {start:%b} – {end.day} {end:%b %Y}"


@dataclass
class Total:
    label: str
    total: str
    previous: str
    change: str | None  # "up 12%", "down 3%", or None when there's nothing to compare
    count: int
    link: str


def _change(now: Decimal, before: Decimal) -> str | None:
    if before <= 0:
        return None
    pct = ((now - before) / before * 100).quantize(Decimal(1))
    if pct == 0:
        return "the same as"
    return f"{'up' if pct > 0 else 'down'} {abs(pct)}% on"


def _url(workspace: Workspace, path: str = "home") -> str:
    return f"{settings.FRONTEND_URL}/w/{workspace.slug}/{path}"


def _week_total(ctx, workspace, table, money, when, done, start, end) -> Total | None:
    from apps.insights import text
    from apps.insights.detectors import one
    from apps.reports.services import Window

    query: dict[str, Any] = {
        "table": table.id,
        "measures": [{"agg": "sum", "field": money.id}, {"agg": "count"}],
    }
    if done:
        query["where"] = {"all": [done]}
    _, now = ctx.run(query, Window("week", start, end), on=when)
    _, before = ctx.run(query, Window("before", start - timedelta(days=7), start), on=when)
    a, b = text.decimal(one(now, "m0")), text.decimal(one(before, "m0"))
    n = int(one(now, "m1") or 0)
    if a == 0 and b == 0:
        return None
    return Total(
        table.label,
        text.money_text(a, money.currency),
        text.money_text(b, money.currency),
        _change(a, b),
        n,
        _url(workspace, f"tables/{table.key}"),
    )


def build(workspace: Workspace, today: date | None = None) -> dict[str, Any] | None:
    """The digest for last week, or None when there's nothing worth an email."""
    from apps.changes.models import ChangeProposal
    from apps.insights import text
    from apps.insights.anomalies import money_tables
    from apps.insights.detectors import debts, low_stock_items
    from apps.insights.models import Insight
    from apps.insights.services import context
    from apps.query.compiler import QueryError
    from apps.query.engine import QueryTimedOut, QueryTooExpensive

    ctx = context(workspace, today)
    if ctx is None:
        return None
    start, end = last_week(ctx.today)
    totals: list[Total] = []
    owed = low = None
    try:
        for table, money, when, done in money_tables(ctx.ssd):
            t = _week_total(ctx, workspace, table, money, when, done, start, end)
            if t is not None:
                totals.append(t)
        d = debts(ctx)
        if d is not None and d.total > 0:
            owed = {
                "total": text.money_text(d.total, d.currency),
                "people": len(d.owing),
                "biggest": [
                    {"name": name, "amount": text.money_text(amount, d.currency)}
                    for _, name, amount in d.owing[:MAX_LISTED]
                ],
            }
        s = low_stock_items(ctx)
        if s is not None and s.low:
            low = {
                "count": len(s.low),
                "label": s.table.label.lower(),
                "items": [name for _, name, _ in s.low[:MAX_LISTED]],
                "url": _url(workspace, f"tables/{s.table.key}"),
            }
    except (QueryError, QueryTooExpensive, QueryTimedOut) as exc:
        logger.warning("Digest query skipped", extra={"error": type(exc).__name__})
    days = {(start + timedelta(days=i)).isoformat() for i in range(7)}
    now = timezone.now()
    unusual = [
        card.sentence
        for card in Insight.objects.filter(
            workspace=workspace, kind="unusual_day", dismissed_at__isnull=True
        ).exclude(snoozed_until__gt=now)
        if card.key.split(":")[2] in days
    ]
    waiting = ChangeProposal.objects.filter(workspace=workspace, status="pending").count()
    if not (totals or owed or low or unusual or waiting):
        return None
    return {
        "workspace_name": workspace.name,
        "week": week_label(start),
        "week_start": start.isoformat(),
        "totals": totals,
        "unusual": unusual,
        "owed": owed,
        "low": low,
        "waiting": waiting,
        "suggestions_url": _url(workspace, "suggestions"),
        "workspace_url": _url(workspace),
        "settings_url": _url(workspace, "settings"),
    }


def recipients(workspace: Workspace):
    return (
        Membership.objects.filter(
            workspace=workspace, role__in=[Role.OWNER, Role.ADMIN], weekly_digest=True
        )
        .exclude(user__email="")
        .select_related("user")
    )


def send_digest(workspace: Workspace, today: date | None = None, *, force: bool = False) -> int:
    """Email last week's digest to each owner and admin who wants it, once per week (or
    again, with ``force``). Returns how many were sent."""
    from .email import render, send_rendered
    from .models import DigestLog

    content = build(workspace, today)
    if content is None:
        logger.info("Digest skipped: a quiet week", extra={"workspace_id": str(workspace.id)})
        return 0
    week = date.fromisoformat(content["week_start"])
    sent = 0
    for member in recipients(workspace):
        user = member.user
        try:
            with transaction.atomic():
                if force:
                    DigestLog.objects.filter(membership=member, week=week).delete()
                DigestLog.objects.create(membership=member, week=week)
                rendered = render("weekly_digest", {**content, "first_name": user.first_name or ""})
                send_rendered("weekly_digest", user.email, rendered, workspace=workspace, user=user)
        except IntegrityError:
            continue  # already sent this week
        sent += 1
    logger.info("Digest sent", extra={"workspace_id": str(workspace.id), "sent": sent})
    return sent


def due(workspace: Workspace, now: datetime | None = None) -> bool:
    """Monday, from DIGEST_HOUR in the workspace's time zone."""
    local = (now or timezone.now()).astimezone(ZoneInfo(workspace.timezone))
    return local.weekday() == 0 and local.hour >= settings.DIGEST_HOUR
