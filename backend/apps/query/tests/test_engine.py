"""The query engine: answers match a direct computation, and unsafe queries never run."""

import random
from collections import defaultdict
from datetime import date
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection

from apps.query.compiler import Compiled, QueryError, period_range
from apps.query.engine import QueryTooExpensive, execute, run_query
from apps.schema_registry import registry
from apps.storage.store import get_record_store
from apps.storage.testing import (
    CUSTOMERS,
    PRODUCTS,
    SALES,
    customer_values,
    product_values,
    sale_values,
)
from apps.tenancy.models import Membership, Organization, Workspace

pytestmark = pytest.mark.django_db

TODAY = date(2025, 6, 15)


@pytest.fixture
def shop(store, owner):
    """5 customers, 4 products, 80 sales across Jan to Jun 2025, 10 without a customer."""
    rng = random.Random(11)  # noqa: S311
    customers = [store.create(CUSTOMERS, customer_values(i), actor=owner) for i in range(5)]
    products = [store.create(PRODUCTS, product_values(i), actor=owner) for i in range(4)]
    sales = []
    for i in range(80):
        day = date(2025, 1 + i % 6, 1 + (i * 7) % 28)
        customer = None if i % 8 == 0 else rng.choice(customers)
        values = sale_values(
            customer.id if customer else None, rng.choice(products).id, day=day, rng=rng
        )
        if i % 5 == 0:
            values["fld_sale_payment_status"] = "unpaid"
            values["fld_sale_amount_paid"] = "0.00"
        sales.append(store.create(SALES, values, actor=owner))
    return {"customers": customers, "products": products, "sales": sales}


def q(store, query):
    return run_query(store.workspace, query, today=TODAY)


def test_totals_by_month_match_a_direct_sum(store, shop):
    result = q(
        store,
        {
            "table": SALES,
            "group_by": [{"field": "fld_sale_date", "bucket": "month"}],
            "measures": [
                {"agg": "sum", "field": "fld_sale_total_amount"},
                {"agg": "count"},
                {"agg": "avg", "field": "fld_sale_quantity"},
            ],
        },
    )
    expected = defaultdict(lambda: [Decimal(0), 0, 0])
    for s in shop["sales"]:
        month = s.values["fld_sale_date"][:7] + "-01"
        expected[month][0] += Decimal(s.values["fld_sale_total_amount"])
        expected[month][1] += 1
        expected[month][2] += s.values["fld_sale_quantity"]
    assert [r["g0"] for r in result.rows] == sorted(expected)  # ordered by the group
    for row in result.rows:
        total, count, quantity = expected[row["g0"]]
        assert row["m0"] == f"{total:.2f}"  # money stays a string with its scale
        assert row["m1"] == count
        assert row["m2"] == str((Decimal(quantity) / count).quantize(Decimal("0.01")))
    labels = [c.label for c in result.columns]
    assert labels == ["Date (month)", "Total", "Number of sales", "Average quantity"]
    assert result.columns[1].type == "money" and result.columns[1].currency == "NGN"
    assert result.columns[0].type == "period"


def test_who_owes_me_the_most(store, shop):
    result = q(
        store,
        {
            "table": SALES,
            "where": {
                "all": [
                    {
                        "field": "fld_sale_payment_status",
                        "op": "in",
                        "value": ["unpaid", "part_paid"],
                    },
                    {"field": "fld_sale_customer", "op": "not_empty"},
                ]
            },
            "group_by": [{"field": "fld_sale_customer"}],
            "measures": [
                {"agg": "sum", "field": "fld_sale_total_amount"},
                {"agg": "sum", "field": "fld_sale_amount_paid"},
            ],
            "order_by": [{"by": "m0", "dir": "desc"}],
            "limit": 3,
        },
    )
    owed = defaultdict(lambda: [Decimal(0), Decimal(0)])
    names = {str(c.id): c.values["fld_customer_name"] for c in shop["customers"]}
    for s in shop["sales"]:
        v = s.values
        if v["fld_sale_payment_status"] in ("unpaid", "part_paid") and v["fld_sale_customer"]:
            owed[v["fld_sale_customer"]][0] += Decimal(v["fld_sale_total_amount"])
            owed[v["fld_sale_customer"]][1] += Decimal(v["fld_sale_amount_paid"])
    top = sorted(owed.items(), key=lambda kv: kv[1][0], reverse=True)[:3]
    assert [(r["g0"]["id"], r["m0"], r["m1"]) for r in result.rows] == [
        (cid, f"{t:.2f}", f"{p:.2f}") for cid, (t, p) in top
    ]
    assert [r["g0"]["title"] for r in result.rows] == [names[cid] for cid, _ in top]
    assert result.truncated == (len(owed) > 3)
    assert result.columns[0].type == "reference" and result.columns[0].table_id == CUSTOMERS


def test_following_links_groups_by_a_linked_field(store, shop):
    result = q(
        store,
        {
            "table": SALES,
            "group_by": [{"field": "fld_customer_area", "via": ["fld_sale_customer"]}],
            "measures": [{"agg": "count"}, {"agg": "count_distinct", "field": "fld_sale_customer"}],
        },
    )
    area = {str(c.id): c.values["fld_customer_area"] for c in shop["customers"]}
    counts, people = defaultdict(int), defaultdict(set)
    for s in shop["sales"]:
        key = area.get(s.values["fld_sale_customer"])  # None: sales with no customer
        counts[key] += 1
        if s.values["fld_sale_customer"]:
            people[key].add(s.values["fld_sale_customer"])
    assert {r["g0"]: r["m0"] for r in result.rows} == dict(counts)
    assert {r["g0"]: r["m1"] for r in result.rows} == {k: len(people[k]) for k in counts}
    assert sum(r["m0"] for r in result.rows) == len(shop["sales"])  # joins never repeat rows
    assert result.columns[0].label == "Customer area"


def test_periods_and_a_total_with_no_grouping(store, shop):
    result = q(
        store,
        {
            "table": SALES,
            "where": {
                "all": [{"field": "fld_sale_date", "op": "in_period", "value": "last_month"}]
            },
            "measures": [{"agg": "sum", "field": "fld_sale_total_amount"}, {"agg": "count"}],
        },
    )
    may = [s for s in shop["sales"] if s.values["fld_sale_date"].startswith("2025-05")]
    total = sum(Decimal(s.values["fld_sale_total_amount"]) for s in may)
    assert result.rows == [{"m0": f"{total:.2f}", "m1": len(may)}]

    assert period_range("this_month", TODAY) == (date(2025, 6, 1), date(2025, 7, 1))
    assert period_range("last_quarter", TODAY) == (date(2025, 1, 1), date(2025, 4, 1))
    assert period_range("this_week", TODAY) == (date(2025, 6, 9), date(2025, 6, 16))
    assert period_range("last_7_days", TODAY) == (date(2025, 6, 9), date(2025, 6, 16))
    assert period_range("last_year", date(2025, 1, 10)) == (date(2024, 1, 1), date(2025, 1, 1))


def test_record_lists_with_select_any_and_sorting(store, shop):
    result = q(
        store,
        {
            "table": SALES,
            "select": [
                {"field": "fld_sale_date"},
                {"field": "fld_sale_customer"},
                {"field": "fld_customer_name", "via": ["fld_sale_customer"]},
                {"field": "fld_sale_total_amount"},
            ],
            "where": {
                "any": [
                    {"field": "fld_sale_payment_status", "op": "eq", "value": "unpaid"},
                    {"field": "fld_sale_total_amount", "op": "gte", "value": "40000"},
                ]
            },
            "order_by": [{"by": "s3", "dir": "desc"}],
            "limit": 5,
        },
    )
    matching = [
        s
        for s in shop["sales"]
        if s.values["fld_sale_payment_status"] == "unpaid"
        or Decimal(s.values["fld_sale_total_amount"]) >= 40000
    ]
    amounts = sorted((Decimal(s.values["fld_sale_total_amount"]) for s in matching), reverse=True)
    assert [Decimal(r["s3"]) for r in result.rows] == amounts[:5]
    assert result.truncated == (len(matching) > 5)
    row = result.rows[0]
    assert set(row) == {"id", "s0", "s1", "s2", "s3"}
    if row["s1"]:
        assert row["s1"]["title"] == row["s2"]

    # No select: the table's first fields, newest records first.
    default = q(store, {"table": CUSTOMERS, "limit": 2})
    assert [c.field_id for c in default.columns][:2] == ["fld_customer_name", "fld_customer_phone"]
    assert len(default.rows) == 2 and default.truncated


def test_text_filters_are_case_insensitive_and_values_are_only_parameters(store, shop):
    name = shop["customers"][0].values["fld_customer_name"]
    result = q(
        store,
        {
            "table": CUSTOMERS,
            "select": [{"field": "fld_customer_name"}],
            "where": {"all": [{"field": "fld_customer_name", "op": "eq", "value": name.upper()}]},
        },
    )
    assert [r["s0"] for r in result.rows] == [name]
    sneaky = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {
                "all": [
                    {
                        "field": "fld_customer_name",
                        "op": "contains",
                        "value": "x'; DROP TABLE business_records; --",
                    }
                ]
            },
        },
    )
    assert sneaky.rows == []
    assert q(store, {"table": CUSTOMERS, "measures": [{"agg": "count"}]}).rows == [{"m0": 5}]


@pytest.mark.parametrize(
    ("query", "where"),
    [
        ({"table": "tbl_nope", "measures": [{"agg": "count"}]}, "table"),
        ({"table": SALES, "measures": [{"agg": "sum", "field": "fld_sale_notes"}]}, "measures.0"),
        ({"table": SALES, "measures": [{"agg": "sum", "field": "fld_nope"}]}, "measures.0"),
        (
            {
                "table": SALES,
                "group_by": [{"field": "fld_sale_quantity", "bucket": "month"}],
                "measures": [{"agg": "count"}],
            },
            "group_by.0",
        ),
        (
            {
                "table": SALES,
                "measures": [{"agg": "count"}],
                "group_by": [{"field": "fld_customer_area", "via": ["fld_sale_quantity"]}],
            },
            "group_by.0",
        ),
        (
            {
                "table": SALES,
                "where": {
                    "all": [{"field": "fld_sale_total_amount", "op": "contains", "value": "1"}]
                },
            },
            "where.0",
        ),
        (
            {
                "table": SALES,
                "where": {
                    "all": [{"field": "fld_sale_date", "op": "in_period", "value": "forever"}]
                },
            },
            "where.0",
        ),
        (
            {
                "table": SALES,
                "where": {"all": [{"field": "fld_sale_total_amount", "op": "gt", "value": "lots"}]},
            },
            "where.0",
        ),
        ({"table": SALES, "group_by": [{"field": "fld_sale_date"}]}, "query"),
        ({"table": SALES, "measures": [{"agg": "count"}], "raw_sql": "SELECT 1"}, "raw_sql"),
        ({"table": SALES, "limit": 100000}, "limit"),
        (
            {
                "table": SALES,
                "where": {
                    "all": [
                        {"field": "fld_sale_quantity", "op": "gt", "value": i} for i in range(21)
                    ]
                },
            },
            "query",
        ),
        ({"table": SALES, "measures": [{"agg": "count"}], "order_by": [{"by": "m7"}]}, "query"),
    ],
)
def test_unsafe_or_impossible_queries_are_refused_with_a_reason(store, shop, query, where):
    with pytest.raises(QueryError) as exc:
        q(store, query)
    assert any(key.startswith(where) for key in exc.value.details), exc.value.details


def test_another_workspaces_records_are_never_counted(store, shop, owner):
    other = Workspace.objects.create(
        organization=Organization.objects.create(name="Other"), name="Other", slug="other"
    )
    Membership.objects.create(user=owner, workspace=other, role="owner")
    registry.publish(
        registry.create_draft(
            other, registry.to_document(store.schema.version) | {"workspace_id": None}
        ),
        published_by=owner,
    )
    get_record_store(other).create(CUSTOMERS, customer_values(99), actor=owner)
    assert q(store, {"table": CUSTOMERS, "measures": [{"agg": "count"}]}).rows == [{"m0": 5}]
    assert run_query(other, {"table": CUSTOMERS, "measures": [{"agg": "count"}]}).rows == [
        {"m0": 1}
    ]


def test_queries_run_read_only_under_the_query_role(store, shop):
    who = execute(Compiled(sql="SELECT current_user AS u", params=[], columns=[], limit=1))
    assert who == [{"u": "syntropy_query"}]
    with pytest.raises(DatabaseError):
        execute(
            Compiled(
                sql="UPDATE business_records SET version = version RETURNING id",
                params=[],
                columns=[],
                limit=1,
            )
        )
    # The role and read-only mode end with the query: writing still works afterwards.
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user, current_setting('transaction_read_only')")
        user, read_only = cursor.fetchone()
    assert user != "syntropy_query" and read_only == "off"


def test_an_over_budget_query_is_refused_before_it_runs(store, shop, settings):
    settings.QUERY_MAX_COST = 0.01
    with pytest.raises(QueryTooExpensive):
        q(store, {"table": SALES, "measures": [{"agg": "count"}]})


def test_none_of_these_choices(store, shop):
    """ "Not cancelled or returned": not_in leaves those out and keeps empty values."""
    result = q(
        store,
        {
            "table": SALES,
            "where": {
                "all": [
                    {"field": "fld_sale_payment_status", "op": "not_in", "value": ["paid"]},
                ]
            },
            "measures": [{"agg": "count"}],
        },
    )
    expected = sum(1 for s in shop["sales"] if s.values.get("fld_sale_payment_status") != "paid")
    assert result.rows[0]["m0"] == expected
