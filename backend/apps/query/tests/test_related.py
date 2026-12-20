"""Related records (ADR-33): has none / has any / counts and totals of the records that
point at a base record, by a link or by matching a value. Answers are checked against a
direct computation, and base rows are never repeated."""

import copy
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

import pytest

from apps.query.compiler import QueryError
from apps.query.engine import parse_spec, run_query
from apps.schema_registry import registry
from apps.storage.store import get_record_store
from apps.storage.testing import CUSTOMERS, SALES, retail_with_policies
from apps.tenancy.models import Membership, Organization, Workspace

pytestmark = pytest.mark.django_db

TODAY = date(2026, 12, 10)
DELIVERIES = "tbl_deliveries"

# A table that names its customer as plain text, with no link: matched by value.
DELIVERIES_TABLE = {
    "id": DELIVERIES,
    "key": "deliveries",
    "label": "Deliveries",
    "icon": "truck",
    "fields": [
        {
            "id": "fld_delivery_ref",
            "key": "ref",
            "label": "Delivery ref",
            "type": "text",
            "required": True,
            "display_role": "title",
        },
        {
            "id": "fld_delivery_customer_name",
            "key": "customer_name",
            "label": "Customer name",
            "type": "text",
            "required": False,
        },
        {
            "id": "fld_delivery_fee",
            "key": "fee",
            "label": "Fee",
            "type": "decimal",
            "required": True,
            "precision": 14,
            "scale": 2,
            "currency": "NGN",
            "min_value": "0",
            "display_role": "money",
        },
    ],
}


@pytest.fixture
def published_ssd():
    doc = retail_with_policies()
    doc["tables"].append(copy.deepcopy(DELIVERIES_TABLE))
    return doc


@pytest.fixture
def town(store, owner, make_customer, make_sale):
    """6 customers (two share a name, as branches of one company), sales for some of them,
    deliveries naming some of them in their own spelling."""
    names = ["Ade Stores", "Bola Ltd", "Chi Foods", "Dayo & Sons", "Ade Stores", "Efe Mart"]
    customers = [make_customer(fld_customer_name=n) for n in names]
    sales = defaultdict(list)
    for i, n in [(0, 3), (1, 1), (3, 2)]:
        for _ in range(n):
            sales[customers[i].id].append(
                make_sale(customer=customers[i], fld_sale_total_amount="1000.00")
            )
    make_sale(customer=None)  # a walk-in sale belongs to nobody
    deliveries = [("  ade   STORES ", "500.00"), ("Bola Ltd", "250.00"), ("Bola ltd", "100.00")]
    deliveries += [("Nobody We Know", "999.00"), (None, "1.00")]
    for i, (who, fee) in enumerate(deliveries):
        values = {"fld_delivery_ref": f"DL-{i}", "fld_delivery_fee": fee}
        if who is not None:
            values["fld_delivery_customer_name"] = who
        store.create(DELIVERIES, values, actor=owner)
    return {"customers": customers, "sales": sales}


def q(store, query):
    return run_query(store.workspace, query, today=TODAY)


BY_LINK = {"table": SALES, "link": "fld_sale_customer"}
BY_NAME = {"table": DELIVERIES, "on": "fld_delivery_customer_name"}


def names(result):
    return sorted(r["s0"] for r in result.rows)


def test_customers_who_never_bought(store, town):
    result = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {"all": [{"related": BY_LINK, "has": "none"}]},
            "select": [{"field": "fld_customer_name"}],
        },
    )
    buyers = set(town["sales"])
    expected = sorted(
        c.values["fld_customer_name"] for c in town["customers"] if c.id not in buyers
    )
    assert names(result) == expected == ["Ade Stores", "Chi Foods", "Efe Mart"]


def test_customers_with_at_least_one_and_with_more_than_two(store, town):
    some = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {"all": [{"related": BY_LINK, "has": "any"}]},
            "measures": [{"agg": "count"}],
        },
    )
    assert some.rows == [{"m0": 3}]
    many = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {"all": [{"related": BY_LINK, "has": "gt", "value": 2}]},
            "select": [{"field": "fld_customer_name"}],
        },
    )
    assert names(many) == ["Ade Stores"]
    # "Spent at least 2000": a total of the related records, compared with a number.
    spent = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {
                "all": [
                    {
                        "related": BY_LINK,
                        "has": "gte",
                        "agg": "sum",
                        "field": "fld_sale_total_amount",
                        "value": "2,000",
                    }
                ]
            },
            "select": [{"field": "fld_customer_name"}],
        },
    )
    assert names(spent) == ["Ade Stores", "Dayo & Sons"]


def test_related_records_can_be_narrowed(store, town):
    first = town["sales"][town["customers"][1].id][0]
    result = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {
                "all": [
                    {
                        "related": BY_LINK
                        | {
                            "where": {
                                "all": [
                                    {"field": "fld_sale_total_amount", "op": "gt", "value": "500"}
                                ]
                            }
                        },
                        "has": "any",
                    }
                ]
            },
            "select": [{"field": "fld_customer_name"}],
        },
    )
    assert first is not None
    assert names(result) == ["Ade Stores", "Bola Ltd", "Dayo & Sons"]


def test_related_columns_list_every_record_including_zeros(store, town):
    result = q(
        store,
        {
            "table": CUSTOMERS,
            "select": [{"field": "fld_customer_name"}],
            "related": [
                {"related": BY_LINK},
                {"related": BY_LINK, "agg": "sum", "field": "fld_sale_total_amount"},
            ],
            "order_by": [{"by": "r0", "dir": "desc"}],
        },
    )
    assert len(result.rows) == len(town["customers"])  # nobody repeated, nobody dropped
    counts = {r["id"]: (r["r0"], r["r1"]) for r in result.rows}
    for c in town["customers"]:
        n = len(town["sales"].get(c.id, []))
        assert counts[str(c.id)] == (n, f"{Decimal(1000 * n):.2f}")
    assert [r["r0"] for r in result.rows] == [3, 2, 1, 0, 0, 0]
    labels = [c.label for c in result.columns]
    assert labels[-2:] == ["Number of sales", "Total (sales)"]


def test_matching_by_value_ignores_case_and_spaces(store, town):
    """Deliveries name the customer as text. Both "Ade Stores" branches match; "Nobody We
    Know" matches no customer and is never counted."""
    result = q(
        store,
        {
            "table": CUSTOMERS,
            "select": [{"field": "fld_customer_name"}],
            "related": [{"related": BY_NAME, "agg": "sum", "field": "fld_delivery_fee"}],
        },
    )
    fees = Counter()
    for r in result.rows:
        fees[r["s0"]] = r["r0"]
    assert fees == {
        "Ade Stores": "500.00",
        "Bola Ltd": "350.00",
        "Chi Foods": "0.00",
        "Dayo & Sons": "0.00",
        "Efe Mart": "0.00",
    }
    assert len(result.rows) == 6
    never = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {"all": [{"related": BY_NAME, "has": "none"}]},
            "measures": [{"agg": "count"}, {"agg": "count_distinct", "field": "fld_customer_name"}],
        },
    )
    assert never.rows == [{"m0": 3, "m1": 3}]


def test_combined_with_ordinary_conditions_and_any(store, town):
    result = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {
                "any": [
                    {"field": "fld_customer_name", "op": "eq", "value": "efe mart"},
                    {"related": BY_NAME, "has": "any"},
                ]
            },
            "select": [{"field": "fld_customer_name"}],
        },
    )
    assert names(result) == ["Ade Stores", "Ade Stores", "Bola Ltd", "Efe Mart"]


@pytest.mark.parametrize(
    "query, message",
    [
        # The link has to point at the base table.
        (
            {
                "table": CUSTOMERS,
                "where": {
                    "all": [
                        {"related": {"table": SALES, "link": "fld_sale_product"}, "has": "none"}
                    ]
                },
            },  # noqa: E501
            "doesn't link to Customers",
        ),
        (
            {
                "table": CUSTOMERS,
                "where": {
                    "all": [
                        {"related": {"table": SALES, "link": "fld_sale_quantity"}, "has": "none"}
                    ]
                },
            },  # noqa: E501
            "isn't a link",
        ),
        (
            {
                "table": CUSTOMERS,
                "where": {
                    "all": [
                        {
                            "related": {"table": "tbl_nothing", "link": "fld_sale_customer"},
                            "has": "none",
                        }
                    ]
                },
            },  # noqa: E501
            "There's no table",
        ),
        (
            {
                "table": CUSTOMERS,
                "where": {
                    "all": [
                        {"related": {"table": DELIVERIES, "on": "fld_delivery_nope"}, "has": "none"}
                    ]
                },
            },  # noqa: E501
            "has no field",
        ),
        (
            {
                "table": CUSTOMERS,
                "where": {
                    "all": [
                        {
                            "related": BY_LINK,
                            "has": "gt",
                            "agg": "sum",
                            "field": "fld_sale_payment_method",
                            "value": 1,
                        }
                    ]
                },
            },  # noqa: E501
            "sum works on numbers",
        ),
        (
            {
                "table": CUSTOMERS,
                "where": {"all": [{"related": BY_LINK, "has": "gt", "value": "lots"}]},
            },  # noqa: E501
            "Compare with a number",
        ),
    ],
)
def test_impossible_related_queries_are_refused(store, town, query, message):
    with pytest.raises(QueryError) as exc:
        q(store, query)
    assert message in str(exc.value.details)


@pytest.mark.parametrize(
    "query, message",
    [
        (
            {"table": CUSTOMERS, "where": {"all": [{"related": {"table": SALES}, "has": "none"}]}},
            'either "link" or "on"',
        ),  # noqa: E501
        (
            {
                "table": CUSTOMERS,
                "where": {
                    "all": [
                        {
                            "related": BY_LINK,
                            "has": "none",
                            "agg": "sum",
                            "field": "fld_sale_total_amount",
                        }
                    ]
                },
            },
            "leave out agg",
        ),  # noqa: E501
        (
            {
                "table": CUSTOMERS,
                "where": {
                    "all": [
                        {
                            "related": BY_LINK
                            | {"where": {"all": [{"related": BY_LINK, "has": "any"}]}},
                            "has": "any",
                        }
                    ]
                },
            },
            "related conditions of their own",
        ),  # noqa: E501
        (
            {"table": CUSTOMERS, "measures": [{"agg": "count"}], "related": [{"related": BY_LINK}]},
            "not a summary",
        ),  # noqa: E501
        ({"table": CUSTOMERS, "related": [{"related": BY_LINK}] * 4}, "at most 3"),
    ],
)
def test_badly_shaped_related_queries_are_refused(query, message):
    with pytest.raises(QueryError) as exc:
        parse_spec(query)
    assert message.lower() in str(exc.value.details).lower()


def test_a_member_cant_reach_a_table_they_werent_given(store, town):
    query = {
        "table": CUSTOMERS,
        "where": {"all": [{"related": BY_LINK, "has": "none"}]},
        "measures": [{"agg": "count"}],
    }
    with pytest.raises(QueryError):
        run_query(store.workspace, query, today=TODAY, allowed_tables=frozenset({CUSTOMERS}))
    ok = run_query(
        store.workspace, query, today=TODAY, allowed_tables=frozenset({CUSTOMERS, SALES})
    )
    assert ok.rows == [{"m0": 3}]


def test_another_workspaces_records_never_count(store, town, owner):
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
    theirs = get_record_store(other)
    theirs.create(
        DELIVERIES,
        {
            "fld_delivery_ref": "X",
            "fld_delivery_customer_name": "Chi Foods",
            "fld_delivery_fee": "5",
        },
        actor=owner,
    )
    never = q(
        store,
        {
            "table": CUSTOMERS,
            "where": {"all": [{"related": BY_NAME, "has": "none"}]},
            "select": [{"field": "fld_customer_name"}],
        },
    )
    assert "Chi Foods" in names(never)
