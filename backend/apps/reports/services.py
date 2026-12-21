"""Check and run reports: the date range, the comparison period and the KPI totals."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from apps.query.compiler import DATED, QueryError, _add_months, period_range
from apps.query.engine import QueryResult, parse_spec, run_query, workspace_today
from apps.query.spec import MAX_LIMIT, FieldRef, QuerySpec
from apps.storage.schema import active_schema
from apps.tenancy.models import Workspace

from .models import Report

PERIODS = [
    "all",
    "today",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "this_quarter",
    "last_quarter",
    "this_year",
    "last_year",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "last_365_days",
    "custom",
]
_MONTHS = {"month": 1, "quarter": 3, "year": 12}


@dataclass
class Window:
    name: str
    start: date | None
    end: date | None  # exclusive

    def as_dict(self) -> dict[str, Any]:
        last = self.end - timedelta(days=1) if self.end else None
        return {
            "name": self.name,
            "start": self.start.isoformat() if self.start else None,
            "end": last.isoformat() if last else None,  # inclusive, as people read dates
        }


def window(name: str, today: date, start: date | None = None, end: date | None = None) -> Window:
    if name == "all":
        return Window("all", None, None)
    if name == "custom":
        if start is None or end is None or end < start:
            raise QueryError({"period": ["Choose a start and an end date."]})
        return Window("custom", start, end + timedelta(days=1))
    try:
        lo, hi = period_range(name, today)
    except ValueError:
        raise QueryError({"period": [f"'{name}' isn't a period we know."]}) from None
    return Window(name, lo, hi)


def previous(w: Window) -> Window | None:
    """The period before: last month for this month, the same number of days otherwise."""
    if w.start is None or w.end is None:
        return None
    for unit, months in _MONTHS.items():
        if w.name.endswith(f"_{unit}"):
            return Window("previous", _add_months(w.start, -months), w.start)
    length = w.end - w.start
    return Window("previous", w.start - length, w.start)


def check_definition(
    workspace: Workspace,
    query: Any,
    date_field: Any,
    allowed_tables: frozenset[str] | None = None,
) -> tuple[QuerySpec, bool]:
    """Validate a report's query and date field against the published structure.

    Returns the parsed query and whether the date field holds date-times (not plain dates)."""
    spec = parse_spec(query)
    schema = active_schema(workspace)
    # Compiling checks every field, type and link without running anything.
    from apps.query.compiler import compile_query

    compile_query(
        schema,
        spec,
        workspace_id=workspace.pk,
        timezone=workspace.timezone,
        today=date.today(),
        allowed_tables=allowed_tables,
    )
    if date_field:
        ref = _date_ref(date_field)
        dated = compile_query(
            schema,
            spec.model_copy(
                update={
                    "where": None,
                    "group_by": [],
                    "measures": [],
                    "select": [ref],
                    "order_by": [],
                }
            ),
            workspace_id=workspace.pk,
            timezone=workspace.timezone,
            today=date.today(),
        )
        column = dated.columns[0]
        if column.type not in {t.value for t in DATED}:
            raise QueryError({"date_field": ["Choose a date field for the date range."]})
        return spec, column.type == "datetime"
    return spec, False


def _date_ref(raw: Any) -> FieldRef:
    try:
        return FieldRef.model_validate(raw)
    except Exception:
        raise QueryError({"date_field": ["Choose a date field for the date range."]}) from None


def _in_window(spec: QuerySpec, ref: FieldRef, w: Window, tz: str, is_dt: bool) -> QuerySpec:
    if w.start is None or w.end is None:
        return spec
    lo, hi = w.start.isoformat(), w.end.isoformat()
    if is_dt:
        zone = ZoneInfo(tz)
        lo = _utc(datetime.combine(w.start, time.min, zone))
        hi = _utc(datetime.combine(w.end, time.min, zone))
    conditions: list[Any] = [
        {"field": ref.field, "via": ref.via, "op": "gte", "value": lo},
        {"field": ref.field, "via": ref.via, "op": "lt", "value": hi},
    ]
    if spec.where is not None:
        conditions.append(spec.where.model_dump(exclude_none=True))
    return QuerySpec.model_validate(
        {**spec.model_dump(exclude_none=True), "where": {"all": conditions}}
    )


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class ReportRun:
    period: Window
    previous_period: Window | None
    result: QueryResult
    totals: QueryResult | None
    previous_totals: QueryResult | None
    margins: tuple[QueryResult, QueryResult] | None = None


def run_report(
    report: Report,
    *,
    period: str | None = None,
    start: date | None = None,
    end: date | None = None,
    compare: bool = False,
    today: date | None = None,
    allowed_tables: frozenset[str] | None = None,
) -> ReportRun:
    workspace = report.workspace
    today = today or workspace_today(workspace)
    spec, is_dt = check_definition(workspace, report.query, report.date_field, allowed_tables)
    run = partial(run_query, workspace, today=today, allowed_tables=allowed_tables)
    ref = _date_ref(report.date_field) if report.date_field else None
    tz = workspace.timezone
    w = window(period or report.default_period, today, start, end) if ref else window("all", today)
    pivot = report.chart == Report.Chart.PIVOT and len(spec.group_by) == 2 and spec.measures
    if pivot:
        spec = spec.model_copy(update={"limit": MAX_LIMIT})
    result = run(_in_window(spec, ref, w, tz, is_dt) if ref else spec)
    margins = None
    if pivot:
        sides = []
        for g in spec.group_by:
            side = spec.model_copy(update={"group_by": [g], "order_by": []})
            sides.append(run(_in_window(side, ref, w, tz, is_dt) if ref else side))
        margins = (sides[0], sides[1])

    totals = prev_totals = None
    prev = previous(w) if compare and ref else None
    if spec.measures and spec.group_by:
        # The KPI row: the same measures over the whole period, without grouping.
        flat = spec.model_copy(update={"group_by": [], "order_by": [], "limit": 1})
        totals = run(_in_window(flat, ref, w, tz, is_dt) if ref else flat)
        if prev is not None:
            prev_totals = run(_in_window(flat, ref, prev, tz, is_dt))
    elif spec.measures and prev is not None:
        prev_totals = run(_in_window(spec, ref, prev, tz, is_dt))
    return ReportRun(w, prev, result, totals, prev_totals, margins)
