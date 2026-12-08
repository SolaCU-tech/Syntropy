"""The Home KPI row (spec section 18): chosen from the structure, each with a comparison."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from apps.reports.starters import _date, _money, sales_table
from apps.tenancy.models import Workspace

from . import text
from .detectors import (
    compare_windows,
    debts,
    low_stock_items,
    one,
    stock_link,
    table_link,
    window_filter,
)
from .services import context


def _change(now: Decimal, before: Decimal) -> str | None:
    if before <= 0:
        return None
    return str(((now - before) / before * 100).quantize(Decimal("0.1")))


def kpis(workspace: Workspace, today: date | None = None) -> list[dict[str, Any]]:
    ctx = context(workspace, today)
    if ctx is None:
        return []
    out: list[dict[str, Any]] = []
    sales = sales_table(ctx.ssd)
    if sales is not None:
        money, when = _money(sales), _date(sales)
        if money is not None and when is not None:
            now_w, prev_w, label = compare_windows(ctx.today)
            query = {
                "table": sales.id,
                "measures": [{"agg": "sum", "field": money.id}, {"agg": "count"}],
            }
            _, now = ctx.run(query, now_w, on=when)
            _, before = ctx.run(query, prev_w, on=when)
            a, b = text.decimal(one(now, "m0")), text.decimal(one(before, "m0"))
            n, m = int(one(now, "m1") or 0), int(one(before, "m1") or 0)
            compare = "the same days last month" if label == "this month" else "the month before"
            link = table_link(sales, window_filter(when, now_w))
            out.append(
                {
                    "key": "revenue",
                    "label": f"{sales.label} {label}",
                    "value": text.money(a, money.currency),
                    "previous": text.money(b, money.currency),
                    "change": _change(a, b),
                    "compared_with": compare,
                    "link": link,
                }
            )
            out.append(
                {
                    "key": "count",
                    "label": f"Number of {sales.label.lower()} {label}",
                    "value": text.count(n),
                    "previous": text.count(m),
                    "change": _change(Decimal(n), Decimal(m)),
                    "compared_with": compare,
                    "link": link,
                }
            )
    d = debts(ctx)
    if d is not None:
        out.append(
            {
                "key": "owed",
                "label": "Owed to you",
                "value": text.money(d.total, d.currency),
                "previous": None,
                "change": None,
                "compared_with": None,
                "link": table_link(d.table, [d.condition]),
            }
        )
    s = low_stock_items(ctx)
    if s is not None:
        out.append(
            {
                "key": "low_stock",
                "label": "Running low" if s.reorder is not None else "Out of stock",
                "value": text.count(len(s.low)),
                "previous": None,
                "change": None,
                "compared_with": None,
                "link": stock_link(s),
            }
        )
    return out
