"""Starter reports made from the structure at activation (spec sections 10 and 19).

Whichever the structure supports, from: Sales summary, Top products, Who owes you, Stock
levels and Expenses. Tables and fields are recognised from their display roles (date,
money, quantity, status, title), their links, and their machine keys, never from record
values. Each starter is made at most once per workspace. When the design said which starters
fit a table (``Table.starters``), only those are made for it, and a table the design gave no
sales, stock or expenses starter is never taken for one.
"""

from __future__ import annotations

import re
from typing import Any

from django.db import IntegrityError, transaction

from apps.schema_registry.ssd import SSD, FieldDef, LogicalType, Table
from apps.tenancy.models import Workspace

from .models import Report

SALES_WORDS = re.compile(r"sale|order|invoice|transaction|receipt|purchase_by|booking")
CUSTOMER_WORDS = re.compile(r"customer|client|buyer|debtor|patient|guest|member")
PRODUCT_WORDS = re.compile(r"product|item|stock|menu|service|good|drug|medicine|inventory")
STOCK_WORDS = re.compile(r"stock|on_hand|in_stock|quantity|qty|balance")
REORDER_WORDS = re.compile(r"reorder|minimum|min_stock|low")
EXPENSE_WORDS = re.compile(r"expense|cost|spend|spending|outgoing")
OWING_OPTIONS = re.compile(r"unpaid|part|owing|owe|credit|pending|outstanding|due|debt")
PAID_WORDS = re.compile(r"paid|deposit")
OWED_WORDS = re.compile(r"balance|due|outstanding|owed|owing|unpaid|receivable")
# Money that isn't what a sale brings in: what it cost, what it made, a price per unit.
NOT_TAKINGS_WORDS = re.compile(
    r"cost|cogs|expense|profit|margin|price|discount|tax|balance|due|commission|budget|limit"
)
TAKINGS_WORDS = re.compile(r"revenue|total|amount|net|sales|takings|value|charge|fee|bill")
# Status choices that mean the sale didn't happen (as in ADR-29 stock rules).
UNDONE_OPTIONS = re.compile(r"cancel|return|void|refund|reject|fail|declin|revers")


def _role(table: Table, role: str) -> list[FieldDef]:
    return [f for f in table.fields if f.display_role == role]


def _money(table: Table) -> FieldDef | None:
    """The money a record of this table brings in: its total or revenue, not its cost,
    profit or unit price (a sale with Unit price, Net revenue, COGS total and Gross profit
    is totalled by Net revenue)."""
    money = [f for f in table.fields if f.type == LogicalType.DECIMAL and f.currency]
    unpaid = [f for f in money if not PAID_WORDS.search(f.key)]
    takings = [f for f in unpaid if not NOT_TAKINGS_WORDS.search(f.key)]
    for group in (takings, unpaid):
        for f in group:
            if TAKINGS_WORDS.search(f.key):
                return f
    return (takings or unpaid or money or [None])[0]


def _date(table: Table) -> FieldDef | None:
    dated = [f for f in table.fields if f.type in (LogicalType.DATE, LogicalType.DATETIME)]
    return next((f for f in dated if f.display_role == "date"), dated[0] if dated else None)


def _links(ssd: SSD, table: Table) -> list[tuple[FieldDef, Table]]:
    out = []
    for rel in ssd.relationships:
        if rel.from_table == table.id:
            f = table.field_by_id(rel.from_field)
            target = ssd.table_by_id(rel.to_table)
            if f is not None and target is not None:
                out.append((f, target))
    return out


_SALES_STARTERS = frozenset({"sales_summary", "top_products", "who_owes"})


def fits(table: Table, *keys: str) -> bool:
    """Whether the design allows any of these starters on ``table`` (no say: all)."""
    return table.starters is None or any(k in table.starters for k in keys)


def sales_table(ssd: SSD) -> Table | None:
    """The table of sales: dated records with money that link to who bought (a customer)
    or what was sold (a product). A table of periods or plans that only links to staff
    ("Sales cycles") is not it, even if its name says sales."""
    candidates = [
        t
        for t in ssd.tables
        if _date(t)
        and _money(t)
        and not EXPENSE_WORDS.search(t.key)
        and _links(ssd, t)
        and fits(t, *_SALES_STARTERS)
    ]

    def score(t: Table) -> tuple:
        targets = [target.key for _, target in _links(ssd, t)]
        buyer = any(CUSTOMER_WORDS.search(k) for k in targets)
        product = any(PRODUCT_WORDS.search(k) for k in targets)
        quantity = any(f.display_role == "quantity" for f in t.fields)
        return (
            -(2 * buyer + 2 * product + quantity + bool(SALES_WORDS.search(t.key))),
            ssd.tables.index(t),
        )

    candidates.sort(key=score)
    return candidates[0] if candidates else None


def done_condition(table: Table) -> dict[str, Any] | None:
    """Leave out records whose status means they didn't happen (cancelled, returned), as the
    owner's own totals do. None when the table has no such status."""
    for f in table.fields:
        if f.type != LogicalType.ENUM or not f.options:
            continue
        undone = [o.key for o in f.options if UNDONE_OPTIONS.search(o.key)]
        if undone and len(undone) < len(f.options):
            # "None of these", so a choice added later still counts.
            return {"field": f.id, "op": "not_in", "value": undone}
    return None


def plan_starters(ssd: SSD) -> list[dict[str, Any]]:
    """The starter report definitions this structure supports, in display order."""
    plans = _plan_starters(ssd)
    allowed = []
    for plan in plans:
        table = ssd.table_by_id(plan["query"]["table"])
        if table is None or fits(table, plan["starter_key"]):
            allowed.append(plan)
    return allowed


def _plan_starters(ssd: SSD) -> list[dict[str, Any]]:
    plans: list[dict[str, Any]] = []
    sales = sales_table(ssd)
    if sales is not None:
        money, when = _money(sales), _date(sales)
        if money is None or when is None:  # pragma: no cover - sales_table checked both
            return plans
        noun = sales.label.lower()
        done = done_condition(sales)
        where = {"where": {"all": [done]}} if done else {}
        plans.append(
            {
                "starter_key": "sales_summary",
                "title": f"{sales.label} summary",
                "description": f"Your {noun} by month: how much and how many.",
                "query": {
                    "table": sales.id,
                    **where,
                    "group_by": [{"field": when.id, "bucket": "month"}],
                    "measures": [{"agg": "sum", "field": money.id}, {"agg": "count"}],
                },
                "date_field": {"field": when.id},
                "default_period": "this_year",
                "chart": "line",
                "pinned": True,
            }
        )
        links = _links(ssd, sales)
        product = next(((f, t) for f, t in links if PRODUCT_WORDS.search(t.key)), None)
        if product is not None:
            f, target = product
            plans.append(
                {
                    "starter_key": "top_products",
                    "title": f"Top {target.label.lower()}",
                    "description": f"Which {target.label.lower()} bring in the most.",
                    "query": {
                        "table": sales.id,
                        **where,
                        "group_by": [{"field": f.id}],
                        "measures": [{"agg": "sum", "field": money.id}, {"agg": "count"}],
                        "order_by": [{"by": "m0", "dir": "desc"}],
                        "limit": 10,
                    },
                    "date_field": {"field": when.id},
                    "default_period": "this_month",
                    "chart": "bar",
                    "pinned": False,
                }
            )
        owes = who_owes(ssd, sales)
        if owes is not None:
            plans.append(owes)
    stock = stock_levels(ssd)
    if stock is not None:
        plans.append(stock)
    expenses = next(
        (
            t
            for t in ssd.tables
            if EXPENSE_WORDS.search(t.key) and _date(t) and _money(t) and fits(t, "expenses")
        ),
        None,
    )
    if expenses is not None:
        money, when = _money(expenses), _date(expenses)
        if money is None or when is None:  # pragma: no cover - checked when picked
            return plans
        plans.append(
            {
                "starter_key": "expenses",
                "title": expenses.label,
                "description": f"Your {expenses.label.lower()} by month.",
                "query": {
                    "table": expenses.id,
                    "group_by": [{"field": when.id, "bucket": "month"}],
                    "measures": [{"agg": "sum", "field": money.id}],
                },
                "date_field": {"field": when.id},
                "default_period": "this_year",
                "chart": "line",
                "pinned": False,
            }
        )
    return plans


def who_owes(ssd: SSD, sales: Table) -> dict[str, Any] | None:
    """What each customer still owes, biggest first: the sales' balance when they have one,
    else the sales not fully paid."""
    customer = next(((f, t) for f, t in _links(ssd, sales) if CUSTOMER_WORDS.search(t.key)), None)
    owed = next(
        (
            f
            for f in sales.fields
            if f.type == LogicalType.DECIMAL and f.currency and OWED_WORDS.search(f.key)
        ),
        None,
    )
    if customer is not None and owed is not None:
        link, target = customer
        return {
            "starter_key": "who_owes_you",
            "title": "Who owes you",
            "description": f"{target.label} who still owe on their {sales.label.lower()}.",
            "query": {
                "table": sales.id,
                "where": {"all": [{"field": owed.id, "op": "gt", "value": 0}]},
                "group_by": [{"field": link.id}],
                "measures": [{"agg": "sum", "field": owed.id}],
                "order_by": [{"by": "m0", "dir": "desc"}],
                "limit": 20,
            },
            "date_field": None,
            "default_period": "all",
            "chart": "bar",
            "pinned": True,
        }
    status = next(
        (
            f
            for f in sales.fields
            if f.type == LogicalType.ENUM
            and any(OWING_OPTIONS.search(o.key) for o in f.options or [])
        ),
        None,
    )
    money = _money(sales)
    settled = next(
        (f for f in sales.fields if f.type == LogicalType.BOOLEAN and PAID_WORDS.search(f.key)),
        None,
    )
    if customer is None or money is None or (status is None and settled is None):
        return None
    if status is not None:
        owing = [o.key for o in status.options or [] if OWING_OPTIONS.search(o.key)]
        condition = {"field": status.id, "op": "in", "value": owing}
    else:  # a yes/no "paid" field
        condition = {"field": settled.id, "op": "eq", "value": False}
    paid = next(
        (
            f
            for f in sales.fields
            if f.type == LogicalType.DECIMAL
            and f.currency
            and PAID_WORDS.search(f.key)
            and f.id != money.id
        ),
        None,
    )
    measures = [{"agg": "sum", "field": money.id}]
    if paid is not None:
        measures.append({"agg": "sum", "field": paid.id})
    link, target = customer
    return {
        "starter_key": "who_owes_you",
        "title": "Who owes you",
        "description": f"{target.label} with {sales.label.lower()} not fully paid.",
        "query": {
            "table": sales.id,
            "where": {"all": [condition]},
            "group_by": [{"field": link.id}],
            "measures": measures,
            "order_by": [{"by": "m0", "dir": "desc"}],
            "limit": 20,
        },
        "date_field": None,
        "default_period": "all",
        "chart": "bar",
        "pinned": True,
    }


def stock_levels(ssd: SSD) -> dict[str, Any] | None:
    # A worked-out "In stock" field (ADR-29) is the stock on hand wherever it is, even on a
    # table that also has a date (a stock item's last delivery).
    for t in ssd.tables:
        stock = next((f for f in t.fields if f.balance is not None), None)
        if stock is not None and fits(t, "stock_levels"):
            plan = _stock_plan(t, stock)
            if plan is not None:
                return plan
    for t in ssd.tables:
        if _date(t) is not None or not fits(t, "stock_levels"):
            continue  # a table of events, not of things on a shelf
        stock = next(
            (
                f
                for f in t.fields
                if f.type in (LogicalType.INTEGER, LogicalType.DECIMAL)
                and not f.currency
                and STOCK_WORDS.search(f.key)
                and not REORDER_WORDS.search(f.key)
            ),
            None,
        )
        if stock is not None:
            plan = _stock_plan(t, stock)
            if plan is not None:
                return plan
    return None


def _stock_plan(t: Table, stock: FieldDef) -> dict[str, Any] | None:
    title = next((f for f in t.fields if f.display_role == "title"), None)
    if title is None:
        return None
    select = [{"field": title.id}, {"field": stock.id}]
    reorder = next((f for f in t.fields if REORDER_WORDS.search(f.key) and f.id != stock.id), None)
    if reorder is not None:
        select.append({"field": reorder.id})
    return {
        "starter_key": "stock_levels",
        "title": "Stock levels",
        "description": f"{t.label} with the least in stock first.",
        "query": {
            "table": t.id,
            "select": select,
            "order_by": [{"by": "s1", "dir": "asc"}],
            "limit": 50,
        },
        "date_field": None,
        "default_period": "all",
        "chart": "table",
        "pinned": False,
    }


def create_starter_reports(workspace: Workspace, ssd: SSD, *, version: int, user=None) -> int:
    """Make the starter reports this structure supports; skip any that already exist."""
    from .services import check_definition

    made = 0
    for plan in plan_starters(ssd):
        check_definition(workspace, plan["query"], plan["date_field"])
        try:
            with transaction.atomic():
                Report.objects.create(
                    workspace=workspace, schema_version=version, created_by=user, **plan
                )
                made += 1
        except IntegrityError:
            continue
    return made
