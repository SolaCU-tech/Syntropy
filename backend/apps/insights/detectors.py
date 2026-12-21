"""The insight detectors (spec section 10). Each one runs ordinary queries through the
query engine, so every number on a card can be checked with a direct query (section 21).

Tables and fields are recognised from the structure the same way as the starter reports:
display roles, links and machine keys, never record values.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from apps.query.compiler import QueryError, _add_months
from apps.query.engine import QueryResult, QueryTimedOut, QueryTooExpensive, run_query
from apps.query.spec import FieldRef, QuerySpec
from apps.reports.services import Window, _in_window
from apps.reports.starters import (
    CUSTOMER_WORDS,
    _date,
    _links,
    _money,
    sales_table,
    stock_levels,
    who_owes,
)
from apps.schema_registry.ssd import SSD, FieldDef, LogicalType, Table
from apps.tenancy.models import Workspace

from . import text

logger = logging.getLogger("syntropy.insights")

CHANGE_THRESHOLD = Decimal(10)  # % change before a period card appears
MOVER_THRESHOLD = Decimal(25)  # % change before a top-mover card appears
MOVER_SHARE = Decimal("0.05")  # ...and the change is at least 5% of the period's total
CONCENTRATION_SHARE = Decimal(50)  # % of sales from the top three
CONCENTRATION_MIN = 5  # customers needed before concentration means anything
MAX_GROUPS = 1000


@dataclass
class Finding:
    key: str
    kind: str
    score: int
    title: str
    template: str
    numbers: dict[str, dict[str, Any]]
    names: dict[str, str]
    headline: str
    query: dict[str, Any]
    why: str
    link: dict[str, Any] | None = None
    chart: dict[str, Any] | None = None
    by_ai: bool = False  # the AI already wrote the sentence (unusual days)

    @property
    def values(self) -> dict[str, str]:
        return {**{k: v["text"] for k, v in self.numbers.items()}, **self.names}

    def sentence(self) -> str:
        return self.template.format(**self.values)


@dataclass
class Context:
    workspace: Workspace
    ssd: SSD
    today: date
    queries: list[dict[str, Any]] = field(default_factory=list)

    @property
    def tz(self) -> str:
        return self.workspace.timezone

    def run(self, query: dict[str, Any] | QuerySpec, w: Window | None = None, *, on=None):
        spec = query if isinstance(query, QuerySpec) else QuerySpec.model_validate(query)
        if w is not None and on is not None:
            spec = _in_window(spec, FieldRef(field=on.id), w, self.tz, is_datetime(on))
        return spec, run_query(self.workspace, spec, today=self.today)


def is_datetime(f: FieldDef) -> bool:
    return f.type == LogicalType.DATETIME


def dump(spec: QuerySpec) -> dict[str, Any]:
    return spec.model_dump(mode="json", exclude_none=True, exclude_defaults=True) | {
        "table": spec.table
    }


def one(result: QueryResult, key: str) -> Any:
    return result.rows[0].get(key) if result.rows else None


def window_filter(on: FieldDef, w: Window) -> list[dict[str, Any]]:
    out = []
    if w.start:
        out.append({"field": on.id, "op": "gte", "value": w.start.isoformat()})
    if w.end:
        out.append({"field": on.id, "op": "lt", "value": w.end.isoformat()})
    return out


def table_link(table: Table, conditions: list[dict[str, Any]], **extra) -> dict[str, Any]:
    link: dict[str, Any] = {"table": table.key}
    if conditions:
        link["filter"] = {"all": conditions}
    link.update(extra)
    return link


def short(d: date) -> str:
    return f"{d.day} {d:%b}"


def compare_windows(today: date) -> tuple[Window, Window, str]:
    """This month so far against the same days last month; in the first week, last month
    against the month before (a few days of data say little)."""
    start = today.replace(day=1)
    if today.day < 7:
        end = start
        start = _add_months(start, -1)
        prev = Window("previous", _add_months(start, -1), start)
        return Window("last_month", start, end), prev, "last month"
    end = today + timedelta(days=1)
    prev_start = _add_months(start, -1)
    prev_end = min(prev_start + (end - start), start)
    return Window("this_month", start, end), Window("previous", prev_start, prev_end), "this month"


# --- Facts shared with the KPI row -------------------------------------------------------


@dataclass
class Debts:
    table: Table
    customers: Table
    condition: dict[str, Any]
    query: dict[str, Any]
    total: Decimal
    owing: list[tuple[str, str, Decimal]]  # (record id, title, owed), biggest first
    oldest: date | None
    currency: str | None


def debts(ctx: Context) -> Debts | None:
    sales = sales_table(ctx.ssd)
    plan = who_owes(ctx.ssd, sales) if sales is not None else None
    money = _money(sales) if sales is not None else None
    when = _date(sales) if sales is not None else None
    if plan is None or sales is None or money is None or when is None:
        return None
    query = {**plan["query"], "limit": MAX_GROUPS}
    spec, result = ctx.run(query)
    two = len(spec.measures) > 1
    owing = []
    for row in result.rows:
        owed = text.decimal(row.get("m0")) - (text.decimal(row.get("m1")) if two else 0)
        ref = row.get("g0")
        if owed > 0 and ref:
            owing.append((ref["id"], ref.get("title") or "Untitled", owed))
    owing.sort(key=lambda o: o[2], reverse=True)
    condition = query["where"]["all"][0]
    link_field = ctx.ssd.table_by_id(sales.id).field_by_id(query["group_by"][0]["field"])
    customers = ctx.ssd.table_by_id(
        next(r.to_table for r in ctx.ssd.relationships if r.from_field == link_field.id)
    )
    _, first = ctx.run(
        {
            "table": sales.id,
            "where": {"all": [condition]},
            "measures": [{"agg": "min", "field": when.id}],
        }
    )
    oldest = one(first, "m0")
    if isinstance(oldest, str):
        oldest = date.fromisoformat(oldest[:10])
    return Debts(
        sales,
        customers,
        condition,
        dump(spec),
        sum((o[2] for o in owing), Decimal(0)),
        owing,
        oldest if owing else None,
        money.currency,
    )


@dataclass
class Stock:
    table: Table
    stock: FieldDef
    reorder: FieldDef | None
    query: dict[str, Any]
    low: list[tuple[str, str, Decimal]]  # (record id, title, on hand), least first


def low_stock_items(ctx: Context) -> Stock | None:
    plan = stock_levels(ctx.ssd)
    if plan is None:
        return None
    query = {**plan["query"], "limit": MAX_GROUPS}
    table = ctx.ssd.table_by_id(query["table"])
    stock = table.field_by_id(query["select"][1]["field"])
    reorder = table.field_by_id(query["select"][2]["field"]) if len(query["select"]) > 2 else None
    spec, result = ctx.run(query)
    low = []
    for row in result.rows:
        on_hand = row.get("s1")
        if on_hand is None:
            continue
        level = (
            text.decimal(row.get("s2"))
            if reorder is not None and row.get("s2") is not None
            else Decimal(0)
        )
        if text.decimal(on_hand) <= level:
            low.append((row["id"], row.get("s0") or "Untitled", text.decimal(on_hand)))
    return Stock(table, stock, reorder, dump(spec), low)


def stock_link(s: Stock) -> dict[str, Any]:
    if s.reorder is None:
        return table_link(s.table, [{"field": s.stock.id, "op": "lte", "value": 0}])
    # "At or below its reorder level" compares two fields, which a table filter can't say:
    # the link sorts by what's left instead.
    return table_link(s.table, [], ordering=s.stock.id)


# --- Detectors ---------------------------------------------------------------------------


def period_change(ctx: Context) -> list[Finding]:
    sales = sales_table(ctx.ssd)
    if sales is None:
        return []
    money, when = _money(sales), _date(sales)
    if money is None or when is None:  # pragma: no cover - sales_table checked both
        return []
    now_w, prev_w, label = compare_windows(ctx.today)
    query = {"table": sales.id, "measures": [{"agg": "sum", "field": money.id}]}
    spec, now = ctx.run(query, now_w, on=when)
    _, before = ctx.run(query, prev_w, on=when)
    a, b = text.decimal(one(now, "m0")), text.decimal(one(before, "m0"))
    if b <= 0:
        return []
    change = (a - b) / b * 100
    if abs(change) < CHANGE_THRESHOLD:
        return []
    up = change > 0
    noun = sales.label.lower()
    if label == "this month":
        template = (
            f"{sales.label} so far this month come to {{now}}, {'up' if up else 'down'} "
            f"{{change}} on the same days last month ({{before}})."
        )
    else:
        template = (
            f"{sales.label} last month came to {{now}}, {'up' if up else 'down'} {{change}} "
            "on the month before ({before})."
        )
    _, trend = ctx.run(
        {
            "table": sales.id,
            "group_by": [{"field": when.id, "bucket": "month"}],
            "measures": [{"agg": "sum", "field": money.id}],
            "order_by": [{"by": "g0", "dir": "asc"}],
        },
        Window("trend", _add_months(now_w.start, -5), now_w.end),
        on=when,
    )
    last = now_w.end - timedelta(days=1)
    plast = prev_w.end - timedelta(days=1)
    return [
        Finding(
            key=f"period_change:{sales.id}:{now_w.start:%Y-%m}:{'up' if up else 'down'}",
            kind="period_change",
            score=70,
            title=f"{sales.label} {'up' if up else 'down'} on last month",
            template=template,
            numbers={
                "now": text.money(a, money.currency),
                "before": text.money(b, money.currency),
                "change": text.percent(change),
            },
            names={},
            headline="now",
            query=dump(_in_window(spec, FieldRef(field=when.id), now_w, ctx.tz, is_datetime(when))),
            why=(
                f"We add up the {money.label.lower()} of your {noun} from {short(now_w.start)} to "
                f"{short(last)} and compare it with {short(prev_w.start)} to {short(plast)}. "
                f"This card shows when the change is {CHANGE_THRESHOLD}% or more."
            ),
            link=table_link(sales, window_filter(when, now_w)),
            chart={
                "kind": "line",
                "type": "money",
                "currency": money.currency,
                "points": [
                    {"label": str(r["g0"]), "value": str(text.decimal(r["m0"]))}
                    for r in trend.rows
                    if r.get("g0")
                ],
            },
        )
    ]


def top_movers(ctx: Context) -> list[Finding]:
    sales = sales_table(ctx.ssd)
    if sales is None:
        return []
    money, when = _money(sales), _date(sales)
    if money is None or when is None:  # pragma: no cover
        return []
    end = ctx.today + timedelta(days=1)
    now_w = Window("last_30_days", end - timedelta(days=30), end)
    prev_w = Window("previous", now_w.start - timedelta(days=30), now_w.start)
    findings = []
    for link_field, _target in _links(ctx.ssd, sales):
        query = {
            "table": sales.id,
            "group_by": [{"field": link_field.id}],
            "measures": [{"agg": "sum", "field": money.id}],
            "limit": MAX_GROUPS,
        }
        spec, now = ctx.run(query, now_w, on=when)
        _, before = ctx.run(query, prev_w, on=when)
        a = {
            r["g0"]["id"]: (r["g0"].get("title"), text.decimal(r["m0"]))
            for r in now.rows
            if r.get("g0")
        }
        b = {
            r["g0"]["id"]: (r["g0"].get("title"), text.decimal(r["m0"]))
            for r in before.rows
            if r.get("g0")
        }
        total = sum((v for _, v in a.values()), Decimal(0))
        moves = []
        for rid, (title, prev) in b.items():
            cur = a.get(rid, (title, Decimal(0)))[1]
            diff = cur - prev
            if prev <= 0 or total <= 0:
                continue
            pct = diff / prev * 100
            if abs(pct) >= MOVER_THRESHOLD and abs(diff) >= total * MOVER_SHARE:
                moves.append((diff, rid, title or "Untitled", cur, prev, pct))
        rising = max((m for m in moves if m[0] > 0), default=None)
        falling = min((m for m in moves if m[0] < 0), default=None)
        for move in (rising, falling):
            if move is None:
                continue
            diff, rid, title, cur, prev, pct = move
            up = diff > 0
            findings.append(
                Finding(
                    key=f"top_mover:{link_field.id}:{rid}:{'up' if up else 'down'}",
                    kind="top_mover",
                    score=60 if up else 65,
                    title=f"{'Rising' if up else 'Falling'} {link_field.label.lower()}",
                    template=(
                        f"{{name}} brought in {{now}} of {sales.label.lower()} in the last "
                        "30 days, "
                        f"{'up' if up else 'down'} {{change}} on the 30 days before ({{before}})."
                    ),
                    numbers={
                        "now": text.money(cur, money.currency),
                        "before": text.money(prev, money.currency),
                        "change": text.percent(pct),
                    },
                    names={"name": title},
                    headline="now",
                    query=dump(
                        _in_window(spec, FieldRef(field=when.id), now_w, ctx.tz, is_datetime(when))
                    ),
                    why=(
                        f"We compare each {link_field.label.lower()}'s "
                        f"{money.label.lower()} over the last 30 days with the 30 days before, "
                        "and show the biggest "
                        f"{'rise' if up else 'fall'} of {MOVER_THRESHOLD}% or more."
                    ),
                    link=table_link(
                        sales,
                        [
                            *window_filter(when, now_w),
                            {"field": link_field.id, "op": "eq", "value": rid},
                        ],
                    ),
                    chart={
                        "kind": "bar",
                        "type": "money",
                        "currency": money.currency,
                        "points": [
                            {"label": "30 days before", "value": str(prev)},
                            {"label": "Last 30 days", "value": str(cur)},
                        ],
                    },
                )
            )
    return findings


def debtors(ctx: Context) -> list[Finding]:
    d = debts(ctx)
    if d is None or not d.owing:
        return []
    n = len(d.owing)
    _, name, top = d.owing[0]
    who = d.customers.label.lower()
    one_who = _singular(d.customers).lower()
    numbers = {"count": text.count(n), "total": text.money(d.total, d.currency)}
    template = (
        f"{{count}} {text.plural(n, one_who, who)} {text.plural(n, 'owes', 'owe')} you {{total}}."
    )
    names = {}
    if n > 1:
        numbers["top"] = text.money(top, d.currency)
        names["name"] = name
        template += " {name} owes the most: {top}."
    if d.oldest is not None:
        age = (ctx.today - d.oldest).days
        if age > 0:
            numbers["days"] = text.days(age)
            unit = text.plural(age, "day", "days")
            template += f" The oldest unpaid {_singular(d.table).lower()} is {{days}} {unit} old."
    return [
        Finding(
            key=f"debtors:{d.table.id}:{ctx.today:%Y-%m}",
            kind="debtors",
            score=90,
            title="Money owed to you",
            template=template,
            numbers=numbers,
            names=names,
            headline="total",
            query=d.query,
            why=(
                f"We add up the {d.table.label.lower()} that aren't fully paid, for each "
                f"{one_who}, taking off what has been paid."
            ),
            link=table_link(d.table, [d.condition]),
            chart={
                "kind": "bar",
                "type": "money",
                "currency": d.currency,
                "points": [{"label": t, "value": str(v)} for _, t, v in d.owing[:5]],
            },
        )
    ]


def _singular(table: Table) -> str:
    """ "Sales" -> "Sale", "Categories" -> "Category" (as the app's singularLabel)."""
    return re.sub(r"s$", "", re.sub(r"ies$", "y", table.label))


def low_stock(ctx: Context) -> list[Finding]:
    s = low_stock_items(ctx)
    if s is None or not s.low:
        return []
    n = len(s.low)
    _, name, left = s.low[0]
    things = s.table.label.lower()
    thing = _singular(s.table).lower()
    level = "at or below their reorder level" if s.reorder is not None else "out of stock"
    if n == 1 and s.reorder is not None:
        level = "at or below its reorder level"
    numbers = {"count": text.count(n), "left": text.quantity(left)}
    least = "{name} has the least: {left} left."
    if left < 0:
        # More sold than the last count: the count is out of date (ADR-29).
        numbers = {"count": text.count(n), "over": text.quantity(-left)}
        least = "{name} has {over} more sold than its last stock count, so it needs a recount."
    looked_at = (
        f"We work out what's in stock for every {thing} (its last stock count, less what was "
        "sold since)"
        if s.stock.balance is not None
        else f"We look at the {s.stock.label.lower()} of every {thing}"
    )
    ids = ",".join(sorted(i for i, _, _ in s.low))
    return [
        Finding(
            key=f"low_stock:{s.table.id}:{hashlib.sha256(ids.encode()).hexdigest()[:12]}",
            kind="low_stock",
            score=80,
            title="Running low",
            template=(
                f"{{count}} {text.plural(n, thing, things)} {text.plural(n, 'is', 'are')} {level}. "
                + least
            ),
            numbers=numbers,
            names={"name": name},
            headline="count",
            query=s.query,
            why=(
                looked_at
                + (
                    f" and compare it with its {s.reorder.label.lower()}."
                    if s.reorder is not None
                    else " and count those with none left."
                )
            ),
            link=stock_link(s),
            chart={
                "kind": "bar",
                "type": "count",
                "currency": None,
                "points": [{"label": t, "value": str(v)} for _, t, v in s.low[:5]],
            },
        )
    ]


def concentration(ctx: Context) -> list[Finding]:
    d_sales = sales_table(ctx.ssd)
    if d_sales is None:
        return []
    money, when = _money(d_sales), _date(d_sales)
    customer = next(
        ((f, t) for f, t in _links(ctx.ssd, d_sales) if CUSTOMER_WORDS.search(t.key)), None
    )
    if customer is None or money is None or when is None:
        return []
    link_field, target = customer
    end = ctx.today + timedelta(days=1)
    w = Window("last_90_days", end - timedelta(days=90), end)
    spec, result = ctx.run(
        {
            "table": d_sales.id,
            "group_by": [{"field": link_field.id}],
            "measures": [{"agg": "sum", "field": money.id}],
            "order_by": [{"by": "m0", "dir": "desc"}],
            "limit": MAX_GROUPS,
        },
        w,
        on=when,
    )
    rows = [
        (r["g0"].get("title") or "Untitled", text.decimal(r["m0"]))
        for r in result.rows
        if r.get("g0")
    ]
    total = sum((v for _, v in rows), Decimal(0))
    if len(rows) < CONCENTRATION_MIN or total <= 0:
        return []
    top = rows[:3]
    top_total = sum((v for _, v in top), Decimal(0))
    share = top_total / total * 100
    if share < CONCENTRATION_SHARE:
        return []
    who = target.label.lower()
    return [
        Finding(
            key=f"concentration:{d_sales.id}:{ctx.today:%Y-%m}",
            kind="concentration",
            score=50,
            title=f"Most {d_sales.label.lower()} from a few {who}",
            template=(
                f"{{share}} of your {d_sales.label.lower()} in the last 90 days came from "
                f"{{top_n}} {who}: {{name1}}, {{name2}} and {{name3}}."
            ),
            numbers={
                "share": text.percent(share),
                "top_n": text.count(3),
                "total": text.money(total, money.currency),
            },
            names={"name1": top[0][0], "name2": top[1][0], "name3": top[2][0]},
            headline="share",
            query=dump(_in_window(spec, FieldRef(field=when.id), w, ctx.tz, is_datetime(when))),
            why=(
                f"We add up {money.label.lower()} for each {_singular(target).lower()} over "
                f"the last 90 days ({text.money_text(total, money.currency)} in all). This card "
                f"shows when the top three bring in {CONCENTRATION_SHARE}% or more."
            ),
            link=table_link(d_sales, window_filter(when, w)),
            chart={
                "kind": "bar",
                "type": "money",
                "currency": money.currency,
                "points": [
                    *({"label": t, "value": str(v)} for t, v in top),
                    {"label": "Everyone else", "value": str(total - top_total)},
                ],
            },
        )
    ]


def unusual_days(ctx: Context) -> list[Finding]:
    """Days far from normal, judged and explained by the AI (apps/insights/anomalies.py)."""
    from . import anomalies

    cands = anomalies.candidates(ctx)
    for c in cands:
        anomalies.gather(ctx, c)
    verdicts = anomalies.judge(ctx.workspace, cands) if cands else {}
    findings = []
    for c in cands:
        show, sentence, by_ai = verdicts[c.key]
        if not show:
            continue
        s = c.series
        noun = s.table.label.lower()
        start = c.day - timedelta(days=27)
        _, trend = ctx.run(
            {
                "table": s.table.id,
                **({"where": {"all": [s.done]}} if s.done else {}),
                "group_by": [{"field": s.when.id, "bucket": "day"}],
                "measures": [{"agg": "sum", "field": s.money.id}],
                "order_by": [{"by": "g0", "dir": "asc"}],
            },
            Window("trend", start, c.day + timedelta(days=1)),
            on=s.when,
        )
        compared = (
            f"the same weekday ({c.names['weekday']}) over the previous "
            f"{anomalies.LOOKBACK_WEEKS} weeks"
            if c.baseline == "weekday"
            else f"every day over the previous {anomalies.LOOKBACK_WEEKS} weeks"
        )
        day_query = {
            "table": s.table.id,
            "where": {"all": anomalies._day_filter(c)},
            "measures": [{"agg": "sum", "field": s.money.id}, {"agg": "count"}],
        }
        findings.append(
            Finding(
                key=c.key,
                kind="unusual_day",
                score=80 if c.high or c.count == 0 else 75,
                title=f"Unusual day: {s.table.label} {'high' if c.high else 'low'} on "
                f"{c.names['day']}",
                template=sentence,
                numbers=c.numbers,
                names=c.names,
                headline="total",
                query=day_query,
                why=(
                    f"We compare the total {s.money.label.lower()} of your {noun} on each of "
                    f"the last {anomalies.RECENT_DAYS} days with {compared}. A day shows here "
                    "when it is far outside the usual range and at least 80% above or 65% "
                    "below it. The numbers come from your records; "
                    + (
                        "the AI read what was different about the day and wrote the reason."
                        if by_ai
                        else "the sentence is a standard one."
                    )
                ),
                link=table_link(s.table, anomalies._day_filter(c)),
                chart={
                    "kind": "line",
                    "type": "money",
                    "currency": s.money.currency,
                    "points": [
                        {"label": str(r["g0"])[:10], "value": str(text.decimal(r["m0"]))}
                        for r in trend.rows
                        if r.get("g0")
                    ],
                },
                by_ai=by_ai,
            )
        )
    return findings


DETECTORS: list[Callable[[Context], list[Finding]]] = [
    debtors,
    low_stock,
    period_change,
    top_movers,
    concentration,
    unusual_days,
]


def detect(ctx: Context) -> list[Finding]:
    findings: list[Finding] = []
    for detector in DETECTORS:
        try:
            findings += detector(ctx)
        except (QueryError, QueryTooExpensive, QueryTimedOut) as exc:
            logger.warning(
                "Insight detector skipped",
                extra={"detector": detector.__name__, "error": type(exc).__name__},
            )
    return findings
