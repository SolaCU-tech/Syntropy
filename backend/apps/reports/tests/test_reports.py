"""Starter reports, periods and comparisons, and the reports API."""

from datetime import date
from decimal import Decimal

import pytest

from apps.reports.models import Report
from apps.reports.services import previous, run_report, window
from apps.reports.starters import create_starter_reports, plan_starters
from apps.storage.testing import CUSTOMERS, PRODUCTS, SALES, customer_values, product_values

pytestmark = pytest.mark.django_db

TODAY = date(2025, 6, 15)


@pytest.fixture
def shop(store, owner):
    customers = [store.create(CUSTOMERS, customer_values(i), actor=owner) for i in range(3)]
    products = [
        store.create(
            PRODUCTS, {**product_values(i), "fld_product_stock_quantity": 50 - i * 20}, actor=owner
        )
        for i in range(3)
    ]
    sales = []
    plan = [
        # day, customer, product, total, paid, status
        ("2025-06-02", 0, 0, "1000.00", "1000.00", "paid"),
        ("2025-06-10", 1, 1, "2500.00", "500.00", "part_paid"),
        ("2025-06-14", 2, 0, "4000.00", "0.00", "unpaid"),
        ("2025-05-20", 1, 2, "3000.00", "0.00", "unpaid"),
        ("2025-05-03", 0, 1, "1500.00", "1500.00", "paid"),
        ("2025-04-11", 2, 2, "800.00", "800.00", "paid"),
    ]
    for day, c, p, total, paid, status in plan:
        sales.append(
            store.create(
                SALES,
                {
                    "fld_sale_date": day,
                    "fld_sale_customer": str(customers[c].id),
                    "fld_sale_product": str(products[p].id),
                    "fld_sale_quantity": 1,
                    "fld_sale_unit_price": total,
                    "fld_sale_total_amount": total,
                    "fld_sale_amount_paid": paid,
                    "fld_sale_payment_status": status,
                },
                actor=owner,
            )
        )
    return {"customers": customers, "products": products, "sales": sales}


def starters(store, owner):
    create_starter_reports(store.workspace, store.schema.ssd, version=1, user=owner)
    return {r.starter_key: r for r in Report.objects.filter(workspace=store.workspace)}


def test_the_retail_structure_gets_four_starter_reports(store, owner):
    keys = [p["starter_key"] for p in plan_starters(store.schema.ssd)]
    assert keys == ["sales_summary", "top_products", "who_owes_you", "stock_levels"]
    made = starters(store, owner)
    assert set(made) == set(keys)
    assert made["sales_summary"].pinned and made["who_owes_you"].pinned
    # Running again makes no duplicates.
    assert create_starter_reports(store.workspace, store.schema.ssd, version=1) == 0


def test_sales_summary_with_a_period_and_comparison(store, owner, shop):
    report = starters(store, owner)["sales_summary"]
    run = run_report(report, period="this_month", compare=True, today=TODAY)
    assert run.period.as_dict() == {
        "name": "this_month",
        "start": "2025-06-01",
        "end": "2025-06-30",
    }
    assert run.previous_period.as_dict()["start"] == "2025-05-01"
    assert run.result.rows == [{"g0": "2025-06-01", "m0": "7500.00", "m1": 3}]
    assert run.totals.rows == [{"m0": "7500.00", "m1": 3}]
    assert run.previous_totals.rows == [{"m0": "4500.00", "m1": 2}]

    everything = run_report(report, period="all", today=TODAY)
    assert [r["g0"] for r in everything.result.rows] == ["2025-04-01", "2025-05-01", "2025-06-01"]
    custom = run_report(
        report, period="custom", start=date(2025, 5, 1), end=date(2025, 6, 2), today=TODAY
    )
    assert custom.totals.rows == [{"m0": "5500.00", "m1": 3}]


def test_who_owes_you_lists_unpaid_sales_by_customer(store, owner, shop):
    run = run_report(starters(store, owner)["who_owes_you"], today=TODAY)
    owing = {}
    for s in shop["sales"]:
        v = s.values
        if v["fld_sale_payment_status"] != "paid":
            t, p = owing.get(v["fld_sale_customer"], (Decimal(0), Decimal(0)))
            owing[v["fld_sale_customer"]] = (
                t + Decimal(v["fld_sale_total_amount"]),
                p + Decimal(v["fld_sale_amount_paid"]),
            )
    ordered = sorted(owing.items(), key=lambda kv: kv[1][0], reverse=True)
    assert [(r["g0"]["id"], r["m0"], r["m1"]) for r in run.result.rows] == [
        (cid, f"{t:.2f}", f"{p:.2f}") for cid, (t, p) in ordered
    ]
    assert run.result.rows[0]["g0"]["title"] == "Customer 1"  # 2,500 + 3,000


def test_top_products_and_stock_levels(store, owner, shop):
    made = starters(store, owner)
    top = run_report(made["top_products"], period="this_month", today=TODAY)
    assert [(r["g0"]["title"], r["m0"]) for r in top.result.rows] == [
        ("Product 0", "5000.00"),
        ("Product 1", "2500.00"),
    ]
    stock = run_report(made["stock_levels"], today=TODAY)
    # In stock is worked out (ADR-29): counts of 10, 30 and 50, less 2 sold of each.
    assert [r["s1"] for r in stock.result.rows] == [8, 28, 48]


def test_periods():
    w = window("last_quarter", TODAY)
    assert previous(w).start == date(2024, 10, 1)
    w = window("last_7_days", TODAY)
    assert (previous(w).start, previous(w).end) == (date(2025, 6, 2), date(2025, 6, 9))
    assert previous(window("all", TODAY)) is None


def url(workspace, suffix=""):
    return f"/api/workspaces/{workspace.id}/reports/{suffix}"


def test_api_create_edit_run_and_delete(store, owner, workspace, client_for, add_member, shop):
    client = client_for(owner)
    body = {
        "title": "Unpaid by area",
        "query": {
            "table": SALES,
            "where": {"all": [{"field": "fld_sale_payment_status", "op": "eq", "value": "unpaid"}]},
            "group_by": [{"field": "fld_customer_area", "via": ["fld_sale_customer"]}],
            "measures": [{"agg": "sum", "field": "fld_sale_total_amount"}],
        },
        "date_field": {"field": "fld_sale_date"},
        "default_period": "this_year",
    }
    created = client.post(url(workspace), body, format="json")
    assert created.status_code == 201, created.data
    rid = created.data["id"]
    assert created.data["schema_version"] == 1

    run = client.post(
        url(workspace, f"{rid}/run/"), {"period": "all", "compare": True}, format="json"
    )
    assert run.status_code == 200, run.data
    assert sum(Decimal(r["m0"]) for r in run.data["result"]["rows"]) == Decimal("7000.00")
    assert run.data["previous_period"] is None  # nothing before "all time"

    bad = client.patch(
        url(workspace, f"{rid}/"),
        {"query": {"table": SALES, "measures": [{"agg": "sum", "field": "fld_sale_notes"}]}},
        format="json",
    )
    assert bad.status_code == 400 and bad.data["code"] == "invalid_query"
    wrong_date = client.patch(
        url(workspace, f"{rid}/"), {"date_field": {"field": "fld_sale_quantity"}}, format="json"
    )
    assert wrong_date.status_code == 400
    assert client.patch(url(workspace, f"{rid}/"), {"pinned": True}, format="json").data["pinned"]

    # A viewer can run reports but not save or delete them; a stranger sees nothing.
    viewer = client_for(add_member("viewer"))
    assert viewer.get(url(workspace)).status_code == 200
    assert viewer.post(url(workspace, f"{rid}/run/"), {}, format="json").status_code == 200
    assert viewer.post(url(workspace), body, format="json").status_code == 403
    assert viewer.delete(url(workspace, f"{rid}/")).status_code == 403
    editor = client_for(add_member("editor"))
    assert editor.post(url(workspace), body, format="json").status_code == 201

    assert client.delete(url(workspace, f"{rid}/")).status_code == 204
    assert not Report.objects.filter(pk=rid).exists()


@pytest.mark.parametrize(
    ("slug", "expected"),
    [
        ("01", ["sales_summary", "top_products", "who_owes_you"]),
        ("02", ["expenses"]),
        ("04", ["sales_summary", "top_products", "who_owes_you"]),
        ("07", ["sales_summary", "top_products", "expenses"]),
        ("08", ["stock_levels", "expenses"]),
    ],
)
def test_starters_for_the_evaluation_businesses(slug, expected):
    from apps.ai.evaluation.runner import case_sources, load_cases
    from apps.ai.proposal import Proposal, SourceSheet, build_ssd
    from apps.schema_registry.ssd import parse_ssd

    case = load_cases([slug])[0]
    sheets = [
        SourceSheet(file=s.file, sheet=sh.name, headers=sh.headers)
        for s in case_sources(case)
        for sh in s.sheets
        if sh.headers
    ]
    built = build_ssd(Proposal.model_validate(case["gold_proposal"]), sheets, currency="NGN")
    assert [p["starter_key"] for p in plan_starters(parse_ssd(built.document))] == expected
