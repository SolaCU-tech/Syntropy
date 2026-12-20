"""The Ask evaluation set: questions with known correct answers (spec section 21).

A small, fixed shop (customers, products and half a year of sales) is loaded into a
throwaway workspace inside a transaction that is always rolled back. Each question has a
gold query AST, or the outcome it should get ("cannot_answer" when the shop doesn't track
it). The model's query is run on the same data and scored on the answer, not the wording of
the query: every column of the gold answer must appear in the model's answer with the same
rows. Top-N questions compare the first rows in order.

``provider="gold"`` replays the gold answers through the whole Ask path (checks our code in
CI); otherwise the configured model is scored.
"""

from __future__ import annotations

import itertools
import json
import random
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.contrib.auth import get_user_model
from django.db import transaction

from apps.ai.ask import from_ast, translate
from apps.ai.client import UsageSink
from apps.ai.providers import FakeProvider, ProviderError, override_provider
from apps.query.engine import run_query

TODAY = date(2025, 6, 20)
S, C, P = "tbl_sales", "tbl_customers", "tbl_products"
TOTAL, PAID, QTY = "fld_sale_total_amount", "fld_sale_amount_paid", "fld_sale_quantity"
WHEN, METHOD, STATUS = "fld_sale_date", "fld_sale_payment_method", "fld_sale_payment_status"
CUST, PROD = "fld_sale_customer", "fld_sale_product"


def _period(name: str) -> dict[str, Any]:
    return {"field": WHEN, "op": "in_period", "value": name}


def _sum(f: str = TOTAL) -> dict[str, Any]:
    return {"agg": "sum", "field": f}


def _related(link: str, where: list[dict[str, Any]], **condition: Any) -> dict[str, Any]:
    """Sales that belong to the base record (a customer or product), narrowed by ``where``."""
    related: dict[str, Any] = {"table": S, "link": link}
    if where:
        related["where"] = {"all": where}
    return {"related": related, **condition}


COUNT = {"agg": "count"}
DESC = [{"by": "m0", "dir": "desc"}]

QUESTIONS: list[dict[str, Any]] = [
    {
        "q": "How much did I sell this month?",
        "gold": {"table": S, "where": {"all": [_period("this_month")]}, "measures": [_sum()]},
    },
    {
        "q": "How many sales did I make last month?",
        "gold": {"table": S, "where": {"all": [_period("last_month")]}, "measures": [COUNT]},
    },
    {
        "q": "What were my total sales each month this year?",
        "gold": {
            "table": S,
            "where": {"all": [_period("this_year")]},
            "group_by": [{"field": WHEN, "bucket": "month"}],
            "measures": [_sum()],
        },
    },
    {
        "q": "Which products sold best last month?",
        "gold": {
            "table": S,
            "where": {"all": [_period("last_month")]},
            "group_by": [{"field": PROD}],
            "measures": [_sum()],
            "order_by": DESC,
            "limit": 10,
        },
    },
    {
        "q": "Who owes me the most?",
        "gold": {
            "table": S,
            "where": {"all": [{"field": STATUS, "op": "in", "value": ["unpaid", "part_paid"]}]},
            "group_by": [{"field": CUST}],
            "measures": [_sum()],
            "order_by": DESC,
            "limit": 1,
        },
    },
    {"q": "How many customers do I have?", "gold": {"table": C, "measures": [COUNT]}},
    {
        "q": "List my customers in Yaba",
        "gold": {
            "table": C,
            "where": {"all": [{"field": "fld_customer_area", "op": "eq", "value": "Yaba"}]},
            "select": [{"field": "fld_customer_name"}],
        },
    },
    {
        "q": "Which products are out of stock?",
        "gold": {
            "table": P,
            "where": {"all": [{"field": "fld_product_in_stock", "op": "lte", "value": 0}]},
            "select": [{"field": "fld_product_name"}],
        },
    },
    {
        "q": "What is my average sale amount?",
        "gold": {"table": S, "measures": [{"agg": "avg", "field": TOTAL}]},
    },
    {
        "q": "How much has Mama Nkechi bought in total?",
        "gold": {
            "table": S,
            "where": {
                "all": [
                    {
                        "field": "fld_customer_name",
                        "via": [CUST],
                        "op": "contains",
                        "value": "mama nkechi",
                    }
                ]
            },
            "measures": [_sum()],
        },
    },
    {
        "q": "How many cartons of Indomie did I sell this year?",
        "gold": {
            "table": S,
            "where": {
                "all": [
                    _period("this_year"),
                    {
                        "field": "fld_product_name",
                        "via": [PROD],
                        "op": "contains",
                        "value": "indomie",
                    },
                ]
            },
            "measures": [_sum(QTY)],
        },
    },
    {
        "q": "Show my sales by payment method this month",
        "gold": {
            "table": S,
            "where": {"all": [_period("this_month")]},
            "group_by": [{"field": METHOD}],
            "measures": [_sum()],
        },
    },
    {
        "q": "How much was paid by transfer last month?",
        "gold": {
            "table": S,
            "where": {
                "all": [_period("last_month"), {"field": METHOD, "op": "eq", "value": "transfer"}]
            },
            "measures": [_sum(PAID)],
        },
    },
    {
        "q": "What's my biggest sale ever?",
        "gold": {"table": S, "measures": [{"agg": "max", "field": TOTAL}]},
    },
    {
        "q": "Which customer bought the most this year?",
        "gold": {
            "table": S,
            "where": {"all": [_period("this_year")]},
            "group_by": [{"field": CUST}],
            "measures": [_sum()],
            "order_by": DESC,
            "limit": 1,
        },
    },
    {
        "q": "How many unpaid sales do I have?",
        "gold": {
            "table": S,
            "where": {"all": [{"field": STATUS, "op": "eq", "value": "unpaid"}]},
            "measures": [COUNT],
        },
    },
    {
        "q": "What are my total sales in each customer area?",
        "gold": {
            "table": S,
            "group_by": [{"field": "fld_customer_area", "via": [CUST]}],
            "measures": [_sum()],
        },
    },
    {
        "q": "Show sales by product category this year",
        "gold": {
            "table": S,
            "where": {"all": [_period("this_year")]},
            "group_by": [{"field": "fld_product_category", "via": [PROD]}],
            "measures": [_sum()],
        },
    },
    {
        "q": "How much did I sell last week?",
        "gold": {"table": S, "where": {"all": [_period("last_week")]}, "measures": [_sum()]},
    },
    {
        "q": "How many sales did I make in the last 30 days?",
        "gold": {"table": S, "where": {"all": [_period("last_30_days")]}, "measures": [COUNT]},
    },
    {
        "q": "What is the average quantity per sale?",
        "gold": {"table": S, "measures": [{"agg": "avg", "field": QTY}]},
    },
    {
        "q": "How much did I sell on 2 June 2025?",
        "gold": {
            "table": S,
            "where": {"all": [{"field": WHEN, "op": "eq", "value": "2025-06-02"}]},
            "measures": [_sum()],
        },
    },
    {
        "q": "What were my total sales in May 2025?",
        "gold": {
            "table": S,
            "where": {
                "all": [
                    {"field": WHEN, "op": "gte", "value": "2025-05-01"},
                    {"field": WHEN, "op": "lt", "value": "2025-06-01"},
                ]
            },
            "measures": [_sum()],
        },
    },
    {
        "q": "Which products have fewer than 10 in stock?",
        "gold": {
            "table": P,
            "where": {"all": [{"field": "fld_product_in_stock", "op": "lt", "value": 10}]},
            "select": [{"field": "fld_product_name"}],
        },
    },
    {
        "q": "Which customers have a credit limit above 50,000 naira?",
        "gold": {
            "table": C,
            "where": {
                "all": [{"field": "fld_customer_credit_limit", "op": "gt", "value": "50000"}]
            },
            "select": [{"field": "fld_customer_name"}],
        },
    },
    {
        "q": "Show my daily sales this week",
        "gold": {
            "table": S,
            "where": {"all": [_period("this_week")]},
            "group_by": [{"field": WHEN, "bucket": "day"}],
            "measures": [_sum()],
        },
    },
    {
        "q": "What are my top 3 products by quantity sold this year?",
        "gold": {
            "table": S,
            "where": {"all": [_period("this_year")]},
            "group_by": [{"field": PROD}],
            "measures": [_sum(QTY)],
            "order_by": DESC,
            "limit": 3,
        },
    },
    {
        "q": "How many different customers bought something this month?",
        "gold": {
            "table": S,
            "where": {"all": [_period("this_month")]},
            "measures": [{"agg": "count_distinct", "field": CUST}],
        },
    },
    {
        "q": "How much money came in through POS this year?",
        "gold": {
            "table": S,
            "where": {"all": [_period("this_year"), {"field": METHOD, "op": "eq", "value": "pos"}]},
            "measures": [_sum(PAID)],
        },
    },
    {
        "q": "Compare my cash and transfer sales this year",
        "gold": {
            "table": S,
            "where": {
                "all": [
                    _period("this_year"),
                    {"field": METHOD, "op": "in", "value": ["cash", "transfer"]},
                ]
            },
            "group_by": [{"field": METHOD}],
            "measures": [_sum()],
        },
    },
    {
        "q": "What is the average price of my beverages?",
        "gold": {
            "table": P,
            "where": {"all": [{"field": "fld_product_category", "op": "eq", "value": "beverages"}]},
            "measures": [{"agg": "avg", "field": "fld_product_unit_price"}],
        },
    },
    {
        "q": "How many sales were part paid?",
        "gold": {
            "table": S,
            "where": {"all": [{"field": STATUS, "op": "eq", "value": "part_paid"}]},
            "measures": [COUNT],
        },
    },
    # Related records (ADR-33): the other direction of a link, from a customer or product
    # to its sales.
    {
        "q": "Which customers have not bought anything in the last 30 days?",
        "gold": {
            "table": C,
            "where": {"all": [_related(CUST, [_period("last_30_days")], has="none")]},
            "select": [{"field": "fld_customer_name"}],
        },
    },
    {
        "q": "Which products have sold more than 30 times this year?",
        "gold": {
            "table": P,
            "where": {"all": [_related(PROD, [_period("this_year")], has="gt", value=30)]},
            "select": [{"field": "fld_product_name"}],
        },
    },
    {
        "q": "List each customer with how much they have bought in total",
        "gold": {
            "table": C,
            "select": [{"field": "fld_customer_name"}],
            "related": [{"related": {"table": S, "link": CUST}, "agg": "sum", "field": TOTAL}],
        },
    },
    {
        "q": "Which customers have more than 8 sales they haven't fully paid for?",
        "gold": {
            "table": C,
            "where": {
                "all": [
                    _related(
                        CUST,
                        [{"field": STATUS, "op": "in", "value": ["unpaid", "part_paid"]}],
                        has="gt",
                        value=8,
                    )
                ]
            },
            "select": [{"field": "fld_customer_name"}],
        },
    },
    {"q": "How much did I spend on rent last month?", "outcome": "cannot_answer"},
    {"q": "How many staff do I have?", "outcome": "cannot_answer"},
    {"q": "What was my profit this month?", "outcome": "cannot_answer"},
    {"q": "Which supplier gives me the best price?", "outcome": "cannot_answer"},
]

CUSTOMERS = [
    ("Mama Nkechi", "Yaba", "100000"),
    ("Ade Stores", "Ikeja", "250000"),
    ("Bola Johnson", "Surulere", "20000"),
    ("Chidi Okafor", "Yaba", "50000"),
    ("Funke Adeyemi", "Lekki", "75000"),
    ("Ibrahim Musa", "Ikeja", None),
    ("Grace Eze", "Yaba", "10000"),
    ("Tunde Bakare", "Lekki", "60000"),
]
PRODUCTS = [
    # name, category, price, stock, reorder level
    ("Rice 50kg bag", "provisions", "65000", 12, 5),
    ("Indomie carton", "provisions", "9500", 40, 10),
    ("Peak Milk tin", "beverages", "1200", 3, 20),
    ("Coca-Cola crate", "beverages", "4800", 0, 5),
    ("Dettol 500ml", "toiletries", "2500", 25, 10),
    ("Detergent 1kg", "household", "1800", 8, 10),
]


def load_shop(store, actor) -> None:
    """The fixed shop: the same records every run."""
    rng = random.Random(7)  # noqa: S311 - fixed sample data
    customers = [
        store.create(
            C,
            {
                "fld_customer_name": name,
                "fld_customer_phone": f"0803{i:07d}",
                "fld_customer_area": area,
                **({"fld_customer_credit_limit": limit} if limit else {}),
            },
            actor=actor,
        )
        for i, (name, area, limit) in enumerate(CUSTOMERS)
    ]
    products = [
        store.create(
            P,
            {
                "fld_product_name": name,
                "fld_product_sku": f"SKU-{i:03d}",
                "fld_product_category": category,
                "fld_product_unit_price": price,
                "fld_product_stock_quantity": stock,
                "fld_product_reorder_level": level,
            },
            actor=actor,
        )
        for i, (name, category, price, stock, level) in enumerate(PRODUCTS)
    ]
    day = date(2025, 1, 2)
    while day <= TODAY:
        for _ in range(rng.choice([0, 1, 1, 2])):
            c, p = rng.randrange(len(customers)), rng.randrange(len(products))
            qty = rng.randint(1, 6)
            total = Decimal(PRODUCTS[p][2]) * qty
            status = rng.choice(["paid", "paid", "paid", "part_paid", "unpaid"])
            paid = total if status == "paid" else (total / 2 if status == "part_paid" else 0)
            store.create(
                S,
                {
                    WHEN: day.isoformat(),
                    CUST: str(customers[c].id),
                    PROD: str(products[p].id),
                    QTY: qty,
                    "fld_sale_unit_price": PRODUCTS[p][2],
                    TOTAL: f"{total:.2f}",
                    PAID: f"{Decimal(paid):.2f}",
                    STATUS: status,
                    METHOD: rng.choice(["cash", "transfer", "pos"]),
                },
                actor=actor,
            )
        day += timedelta(days=1)
    # Count the shelves after the sales, so "In stock" equals the counts above (ADR-29).
    for product, (_name, _category, _price, stock, _level) in zip(products, PRODUCTS, strict=True):
        store.update(
            P,
            product.id,
            {"fld_product_stock_quantity": stock},
            expected_version=product.version,
            actor=actor,
        )


# --- Scoring -----------------------------------------------------------------------------


def _norm(value: Any) -> Any:
    if isinstance(value, dict) and "id" in value:
        return str(value["id"])
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int | float | Decimal):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    if isinstance(value, str) and re.fullmatch(r"-?\d+(\.\d+)?", value):
        try:
            return Decimal(value).quantize(Decimal("0.01"))
        except InvalidOperation:  # pragma: no cover
            return value
    return value


def _columns(result: dict[str, Any]) -> list[str]:
    return [c["key"] for c in result["columns"]]


def same_answer(gold: dict[str, Any], got: dict[str, Any], *, ordered: bool) -> bool:
    """Every gold column is in the model's answer, with the same rows."""
    gold_rows = [[_norm(r.get(k)) for k in _columns(gold)] for r in gold["rows"]]
    got_rows = [{k: _norm(r.get(k)) for k in _columns(got)} for r in got["rows"]]
    if ordered:
        if len(got_rows) < len(gold_rows):
            return False
        got_rows = got_rows[: len(gold_rows)]
    elif len(got_rows) != len(gold_rows):
        return False
    gold_cols = list(zip(*gold_rows, strict=True)) if gold_rows else [()] * len(_columns(gold))
    candidates = []
    for col in gold_cols:
        wanted = sorted(map(repr, col))
        options = [k for k in _columns(got) if sorted(repr(r[k]) for r in got_rows) == wanted]
        if not options:
            return False
        candidates.append(options)
    for mapping in itertools.islice(itertools.product(*candidates), 500):
        projected = [tuple(r[k] for k in mapping) for r in got_rows]
        expected = [tuple(r) for r in gold_rows]
        if ordered and _ties_free(expected):
            if [repr(p) for p in projected] == [repr(e) for e in expected]:
                return True
        elif sorted(map(repr, projected)) == sorted(map(repr, expected)):
            return True
    return False


def _ties_free(rows: list[tuple]) -> bool:
    return len({repr(r[-1]) for r in rows}) == len(rows)


@dataclass
class AskResult:
    question: str
    expected: str
    outcome: str = "error"
    passed: bool = False
    interpretation: str = ""
    note: str = ""
    seconds: float = 0.0


@dataclass
class AskRun:
    results: list[AskResult] = field(default_factory=list)
    sink: UsageSink = field(default_factory=UsageSink)

    @property
    def score(self) -> float:
        return (
            round(sum(r.passed for r in self.results) / len(self.results), 3)
            if self.results
            else 0.0
        )


def _gold_responder(request) -> Any:
    match = re.search(r"<question>\n(.*?)\n</question>", request.prompt, re.S)
    question = json.loads(match.group(1)) if match else ""
    for item in QUESTIONS:
        if item["q"] == question:
            if item.get("outcome") == "cannot_answer":
                return {
                    "outcome": "cannot_answer",
                    "interpretation": "",
                    "title": "",
                    "table": None,
                    "chart": "auto",
                    "missing": "that",
                }
            return from_ast(item["gold"], title=question[:60], interpretation=question)
    raise ProviderError("No gold answer for this question")


def run_ask_eval(provider: str = "gold", only: list[int] | None = None, progress=None) -> AskRun:
    from apps.schema_registry import registry
    from apps.schema_registry.examples import load_retail_ssd
    from apps.storage.schema import active_schema
    from apps.storage.store import get_record_store
    from apps.tenancy.services import create_workspace

    run = AskRun()
    with transaction.atomic():
        user = get_user_model().objects.create_user(
            username=f"ask-eval-{datetime.now():%H%M%S%f}", password=None
        )
        workspace = create_workspace(user, "Ask evaluation shop")
        registry.publish(registry.create_draft(workspace, load_retail_ssd()), published_by=user)
        load_shop(get_record_store(workspace), user)
        schema = active_schema(workspace)
        for i, item in enumerate(QUESTIONS, start=1):
            if only and i not in only:
                continue
            result = _run_one(item, workspace, schema, provider, run.sink)
            run.results.append(result)
            if progress:
                progress(i, result)
        transaction.set_rollback(True)
    return run


def _run_one(item, workspace, schema, provider, sink) -> AskResult:
    expected = item.get("outcome", "answer")
    result = AskResult(item["q"], expected)
    started = time.monotonic()
    try:
        if provider == "gold":
            with override_provider(FakeProvider(_gold_responder, model="gold")):
                outcome = translate(
                    workspace,
                    schema,
                    item["q"],
                    today=TODAY,
                    timezone=workspace.timezone,
                    sink=sink,
                )
        else:
            outcome = translate(
                workspace, schema, item["q"], today=TODAY, timezone=workspace.timezone, sink=sink
            )
    except ProviderError as exc:
        result.note = f"{exc.code}: {exc}"
        return result
    finally:
        result.seconds = round(time.monotonic() - started, 1)
    result.outcome = outcome.outcome
    result.interpretation = outcome.interpretation or outcome.message or ""
    if expected != "answer":
        result.passed = outcome.outcome == expected
        if not result.passed:
            result.note = f"Expected {expected}, got {outcome.outcome}"
        return result
    if outcome.query is None:
        result.note = outcome.message or outcome.clarify_question or "No query"
        return result
    gold = run_query(workspace, item["gold"], today=TODAY).as_dict()
    got = run_query(workspace, outcome.query, today=TODAY).as_dict()
    result.passed = same_answer(gold, got, ordered=bool(item["gold"].get("order_by")))
    if not result.passed:
        result.note = "Different answer: " + json.dumps(outcome.query)[:300]
    return result


def markdown_report(run: AskRun, *, provider: str, model: str) -> str:
    passed = sum(r.passed for r in run.results)
    lines = [
        f"# Ask evaluation set results: {provider}",
        "",
        f"Run {datetime.now():%d %b %Y %H:%M}. Model: {model}. Questions: {len(run.results)}. "
        f"Correct: {passed} ({run.score:.0%}). AI cost: ${run.sink.cost:.4f}, "
        f"{run.sink.calls} AI calls, {run.sink.retries} retries.",
        "",
        "| # | Question | Expected | Got | Correct | Time | What it computed / note |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for i, r in enumerate(run.results, start=1):
        note = (r.note or r.interpretation).replace("|", "/").replace("\n", " ")
        lines.append(
            f"| {i} | {r.question} | {r.expected} | {r.outcome} | "
            f"{'yes' if r.passed else '**no**'} | {r.seconds:.1f}s | {note} |"
        )
    return "\n".join(lines)
