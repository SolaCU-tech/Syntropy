"""Report ideas for the Suggestions feed (spec section 19, Phase 6 step 5).

Two sources, both turned into "add a report" proposals the owner approves:

* **Questions asked again and again.** Every answered Ask question is kept for 90 days
  (``AskedQuestion``). A question whose query was asked on three or more different days, and
  isn't a saved report yet, is suggested as one. "This month" and "last month" count as the
  same question: the date range becomes the report's period.
* **Tables and fields no report covers.** A table with records that no report reads gets one
  report that fits its fields: money by month when it has a date and money, money by what it
  links to, or a count by one of its lists of choices. A list of choices no report groups by
  gets a count by it.

Nothing here calls the AI: the questions were already turned into queries when asked, and
the coverage ideas come from the structure (field types, display roles, links).
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import timedelta
from typing import Any

from django.db.models import Count
from django.utils import timezone

from apps.reports.models import Report
from apps.schema_registry.ssd.models import LogicalType, Table
from apps.storage.models import BusinessRecord
from apps.storage.schema import active_schema

from .models import AskedQuestion, ChangeProposal

KEEP_QUESTIONS = timedelta(days=90)
ASKED_DAYS = 3  # different days a question must be asked on
LOOK_BACK = timedelta(days=60)
MIN_ROWS = 10
MAX_IDEAS = 6  # coverage ideas per run, so the feed isn't flooded


# --- Questions asked again and again ------------------------------------------------------------


def as_report(query: dict[str, Any]) -> tuple[dict[str, Any], dict | None, str]:
    """(query without its date range, date field, period): the date range of a question
    becomes the report's period, so the report keeps working as time moves on."""
    query = copy.deepcopy(query)
    where = query.get("where") or {}
    conditions = where.get("all") or []
    dated = [
        c
        for c in conditions
        if isinstance(c, dict) and c.get("op") == "in_period" and not c.get("via")
    ]
    if len(dated) != 1 or where.get("any"):
        return query, None, "all"
    condition = dated[0]
    rest = [c for c in conditions if c is not condition]
    if rest:
        query["where"] = {"all": rest}
    else:
        query.pop("where", None)
    return query, {"field": condition["field"]}, str(condition.get("value") or "all")


def query_hash(query: dict[str, Any]) -> str:
    bare, date_field, _period = as_report(query)
    return _digest(bare, date_field)


def remember(workspace, question: str, outcome, user) -> None:
    """Keep an answered question (called by Ask)."""
    if outcome.query is None:
        return
    AskedQuestion.objects.create(
        workspace=workspace,
        question=question[:300],
        title=(outcome.title or "")[:120],
        chart=(outcome.chart or "")[:10],
        query=outcome.query,
        query_hash=query_hash(outcome.query),
        asked_by=user if getattr(user, "is_authenticated", False) else None,
    )


def forget_old() -> int:
    """Nightly clean-up: questions older than 90 days."""
    return AskedQuestion.objects.filter(created_at__lt=timezone.now() - KEEP_QUESTIONS).delete()[0]


def _digest(bare: dict[str, Any], date_field: dict | None) -> str:
    return hashlib.sha256(
        json.dumps([bare, date_field], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _saved(workspace) -> set[str]:
    """The saved reports, hashed the way questions are (with and without their date)."""
    out = set()
    for report in Report.objects.filter(workspace=workspace):
        bare, _d, _p = as_report(report.query or {})
        date_field = {"field": report.date_field["field"]} if report.date_field else None
        out |= {_digest(bare, date_field), query_hash(report.query or {})}
    return out


def _often_asked(workspace) -> list[dict[str, Any]]:
    since = timezone.now() - LOOK_BACK
    groups: dict[str, list[AskedQuestion]] = {}
    for q in AskedQuestion.objects.filter(workspace=workspace, created_at__gte=since).order_by(
        "created_at"
    ):
        groups.setdefault(q.query_hash, []).append(q)
    saved = _saved(workspace)
    out = []
    for digest, asked in groups.items():
        days = {timezone.localtime(q.created_at).date() for q in asked}
        if len(days) < ASKED_DAYS or digest in saved:
            continue
        latest = asked[-1]
        query, date_field, period = as_report(latest.query)
        title = latest.title or latest.question
        questions = list(dict.fromkeys(q.question for q in reversed(asked)))[:3]
        out.append(
            _idea(
                title=title,
                description=latest.question,
                query=query,
                date_field=date_field,
                period=period,
                chart=latest.chart or "auto",
                source="detector:asked",
                explanation=(
                    f"This question was asked on {len(days)} different days. As a saved "
                    "report it is one tap away, runs without the AI, and can be pinned to Home."
                ),
                evidence=[f'Asked as: "{q}"' for q in questions],
                key=f"report:asked:{digest[:16]}",
            )
        )
    return out


# --- Tables and fields no report covers ---------------------------------------------------------


def _date(table: Table):
    dated = [f for f in table.fields if f.type in (LogicalType.DATE, LogicalType.DATETIME)]
    return next((f for f in dated if f.display_role == "date"), dated[0] if dated else None)


def _money(table: Table):
    from apps.reports.starters import _money as starter_money

    return starter_money(table)


def _choices(table: Table) -> list:
    return [f for f in table.fields if f.type == LogicalType.ENUM and f.options]


def _used(workspace) -> str:
    """Every report's query and date field, as one string to look IDs up in."""
    return " ".join(
        json.dumps([r.query, r.date_field]) for r in Report.objects.filter(workspace=workspace)
    )


def _uncovered(workspace) -> list[dict[str, Any]]:
    schema = active_schema(workspace)
    ssd = schema.ssd
    used = _used(workspace)
    counts = {
        row["table_id"]: row["n"]
        for row in BusinessRecord.objects.filter(workspace=workspace)
        .values("table_id")
        .annotate(n=Count("id"))
    }
    links: dict[str, list] = {}
    for rel in ssd.relationships:
        table = ssd.table_by_id(rel.from_table)
        target = ssd.table_by_id(rel.to_table)
        f = table.field_by_id(rel.from_field) if table else None
        if f is not None and target is not None:
            links.setdefault(rel.from_table, []).append((f, target))
    out: list[dict[str, Any]] = []
    for table in ssd.tables:
        if counts.get(table.id, 0) < MIN_ROWS:
            continue
        when, money = _date(table), _money(table)
        if table.id not in used:
            out += _for_table(table, when, money, links.get(table.id, []))
            continue
        for f in _choices(table):
            if f.id not in used:
                out.append(_by_choice(table, f, when, money))
    return out[:MAX_IDEAS]


def _measures(money) -> list[dict[str, Any]]:
    return [{"agg": "sum", "field": money.id}, {"agg": "count"}] if money else [{"agg": "count"}]


def _for_table(table: Table, when, money, links) -> list[dict[str, Any]]:
    noun = table.label.lower()
    if when is not None and money is not None:
        return [
            _idea(
                title=f"{table.label} by month",
                description=f"Your {noun} by month: how much and how many.",
                query={
                    "table": table.id,
                    "group_by": [{"field": when.id, "bucket": "month"}],
                    "measures": _measures(money),
                },
                date_field={"field": when.id},
                period="this_year",
                chart="line",
                source="detector:uncovered",
                explanation=f"No report shows your {noun} yet.",
                evidence=[f"{table.label} has a date ({when.label}) and money ({money.label})."],
                key=f"report:table:{table.id}:month",
            )
        ]
    if money is not None and links:
        link, target = links[0]
        return [
            _idea(
                title=f"{money.label} by {link.label.lower()}",
                description=f"Which {target.label.lower()} account for the most {noun}.",
                query={
                    "table": table.id,
                    "group_by": [{"field": link.id}],
                    "measures": _measures(money),
                    "order_by": [{"by": "m0", "dir": "desc"}],
                    "limit": 10,
                },
                date_field={"field": when.id} if when else None,
                period="all",
                chart="bar",
                source="detector:uncovered",
                explanation=f"No report shows your {noun} yet.",
                evidence=[f"{table.label} links to {target.label} and has {money.label}."],
                key=f"report:table:{table.id}:link",
            )
        ]
    choices = _choices(table)
    if choices:
        return [_by_choice(table, choices[0], when, money)]
    if when is not None:
        return [
            _idea(
                title=f"{table.label} by month",
                description=f"How many {noun} each month.",
                query={
                    "table": table.id,
                    "group_by": [{"field": when.id, "bucket": "month"}],
                    "measures": [{"agg": "count"}],
                },
                date_field={"field": when.id},
                period="this_year",
                chart="line",
                source="detector:uncovered",
                explanation=f"No report shows your {noun} yet.",
                evidence=[f"{table.label} has a date ({when.label})."],
                key=f"report:table:{table.id}:count",
            )
        ]
    return []


def _by_choice(table: Table, f, when, money) -> dict[str, Any]:
    noun = table.label.lower()
    return _idea(
        title=f"{table.label} by {f.label.lower()}",
        description=f"Your {noun} for each {f.label.lower()}.",
        query={
            "table": table.id,
            "group_by": [{"field": f.id}],
            "measures": _measures(money),
            "order_by": [{"by": "m0", "dir": "desc"}],
        },
        date_field={"field": when.id} if when else None,
        period="all",
        chart="bar",
        source="detector:uncovered",
        explanation=f"No report groups your {noun} by {f.label} yet.",
        evidence=[f"{f.label} has {len(f.options or [])} choices."],
        key=f"report:field:{table.id}:{f.id}",
    )


# --- Putting it together ------------------------------------------------------------------------


def _idea(
    *,
    title: str,
    description: str,
    query: dict[str, Any],
    date_field: dict | None,
    period: str,
    chart: str,
    source: str,
    explanation: str,
    evidence: list[str],
    key: str,
) -> dict[str, Any]:
    op: dict[str, Any] = {
        "op": "add_report",
        "title": title[:120],
        "description": description[:300],
        "query": query,
        "default_period": period,
        "chart": chart if chart in Report.Chart.values else "auto",
    }
    if date_field:
        op["date_field"] = date_field
    return {
        "kind": "report",
        "source": source,
        "title": f"Save a report: {title}"[:160],
        "explanation": explanation,
        "evidence": evidence,
        "operations": [op],
        "dedupe_key": key,
    }


def ideas(workspace) -> list[dict[str, Any]]:
    return _often_asked(workspace) + _uncovered(workspace)


def suggest(workspace) -> list[ChangeProposal]:
    from .engine import propose
    from .operations import ChangeError

    made = []
    for p in ideas(workspace):
        try:
            proposal = propose(workspace, **p)
        except ChangeError:
            continue
        if proposal is not None:
            made.append(proposal)
    return made
