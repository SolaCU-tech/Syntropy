"""Advanced reports (Phase 7 step 6): worked-out measures and cross-tables."""

from datetime import date

import pytest

from apps.query.compiler import QueryError
from apps.query.engine import run_query
from apps.reports.models import Report
from apps.reports.services import run_report
from apps.storage.testing import SALES

pytestmark = pytest.mark.django_db

TODAY = date(2025, 6, 15)
TOTAL, PAID, QTY = "fld_sale_total_amount", "fld_sale_amount_paid", "fld_sale_quantity"
STATUS, METHOD = "fld_sale_payment_status", "fld_sale_payment_method"


@pytest.fixture
def sales(make_sale, make_product):
    product = make_product()
    plan = [
        # date, qty, total, paid, status, method
        ("2025-05-03", 2, "1000.00", "1000.00", "paid", "cash"),
        ("2025-05-20", 1, "3000.00", "0.00", "unpaid", "transfer"),
        ("2025-06-02", 4, "2000.00", "2000.00", "paid", "transfer"),
        ("2025-06-10", 5, "2500.00", "500.00", "part_paid", "cash"),
        ("2025-06-14", 3, "4000.00", "0.00", "unpaid", "cash"),
    ]
    return [
        make_sale(
            product=product,
            fld_sale_date=d,
            fld_sale_quantity=q,
            fld_sale_unit_price="500.00",
            fld_sale_total_amount=t,
            fld_sale_amount_paid=p,
            fld_sale_payment_status=s,
            fld_sale_payment_method=m,
        )
        for d, q, t, p, s, m in plan
    ]


def measures():
    return [
        {"agg": "sum", "field": TOTAL},
        {"agg": "sum", "field": PAID},
        {"agg": "sum", "field": QTY},
    ]


CALCS = [
    {
        "label": "Still owed",
        "format": "money",
        "expr": {"op": "-", "left": {"measure": 0}, "right": {"measure": 1}},
    },
    {
        "label": "Share paid",
        "format": "percent",
        "expr": {"op": "/", "left": {"measure": 1}, "right": {"measure": 0}},
    },
    {
        "label": "Average price",
        "format": "money",
        "expr": {"op": "/", "left": {"measure": 0}, "right": {"measure": 2}},
    },
]


def test_worked_out_measures_by_month(workspace, sales):
    result = run_query(
        workspace,
        {
            "table": SALES,
            "group_by": [{"field": "fld_sale_date", "bucket": "month"}],
            "measures": measures(),
            "calcs": CALCS,
            "order_by": [{"by": "c0", "dir": "desc"}],
        },
        today=TODAY,
    ).as_dict()
    cols = {c["key"]: c for c in result["columns"]}
    assert cols["c0"]["label"] == "Still owed"
    assert cols["c0"]["type"] == "money"
    assert cols["c0"]["currency"] == "NGN"
    assert cols["c1"]["type"] == "percent"
    rows = {r["g0"]: r for r in result["rows"]}
    june, may = rows["2025-06-01"], rows["2025-05-01"]
    assert june["c0"] == "6000.00"  # 8500 - 2500
    assert june["c1"] == "0.2941"  # 2500 / 8500
    assert june["c2"] == "708.33"  # 8500 / 12
    assert may["c0"] == "3000.00"
    assert may["c1"] == "0.2500"
    assert [r["g0"] for r in result["rows"]] == ["2025-06-01", "2025-05-01"]


def test_dividing_by_zero_gives_no_value(workspace, sales):
    result = run_query(
        workspace,
        {
            "table": SALES,
            "where": {"all": [{"field": STATUS, "op": "eq", "value": "unpaid"}]},
            "measures": [{"agg": "sum", "field": PAID}, {"agg": "sum", "field": TOTAL}],
            "calcs": [
                {
                    "label": "Paid per naira",
                    "expr": {"op": "/", "left": {"measure": 1}, "right": {"measure": 0}},
                },
                {
                    "label": "Plus ten",
                    "expr": {"op": "+", "left": {"measure": 1}, "right": {"number": "10"}},
                },
            ],
        },
        today=TODAY,
    )
    assert result.as_dict()["rows"] == [
        {"m0": "0.00", "m1": "7000.00", "c0": None, "c1": "7010.00"}
    ]


def test_a_worked_out_measure_needs_measures_it_has(workspace, sales):
    with pytest.raises(QueryError):
        run_query(
            workspace,
            {
                "table": SALES,
                "measures": [{"agg": "count"}],
                "calcs": [
                    {
                        "label": "X",
                        "expr": {"op": "+", "left": {"measure": 3}, "right": {"number": "1"}},
                    }
                ],
            },
            today=TODAY,
        )


def test_a_cross_table_has_row_and_column_totals_from_the_database(workspace, sales):
    report = Report.objects.create(
        workspace=workspace,
        title="Sales by status and how paid",
        query={
            "table": SALES,
            "group_by": [{"field": STATUS}, {"field": METHOD}],
            "measures": [{"agg": "sum", "field": TOTAL}, {"agg": "avg", "field": QTY}],
        },
        date_field={"field": "fld_sale_date"},
        chart="pivot",
    )
    run = run_report(report, period="all", today=TODAY)
    cells = {(r["g0"], r["g1"]): r["m0"] for r in run.result.as_dict()["rows"]}
    assert cells[("unpaid", "cash")] == "4000.00"
    assert cells[("unpaid", "transfer")] == "3000.00"
    rows, columns = (m.as_dict()["rows"] for m in run.margins)
    by_status = {r["g0"]: (r["m0"], r["m1"]) for r in rows}
    assert by_status["unpaid"] == ("7000.00", "2.00")  # an average, not a sum of averages
    by_method = {r["g0"]: r["m0"] for r in columns}
    assert by_method == {"cash": "7500.00", "transfer": "5000.00"}
    assert run.totals.as_dict()["rows"][0]["m0"] == "12500.00"


def test_the_run_api_returns_the_margins(client, workspace, owner, sales):
    report = Report.objects.create(
        workspace=workspace,
        title="Cross",
        query={
            "table": SALES,
            "group_by": [{"field": STATUS}, {"field": METHOD}],
            "measures": [{"agg": "count"}],
        },
        chart="pivot",
    )
    client.force_login(owner)
    res = client.post(
        f"/api/workspaces/{workspace.id}/reports/{report.id}/run/",
        {"compare": False},
        content_type="application/json",
    )
    assert res.status_code == 200, res.content
    body = res.json()
    assert {r["g0"]: r["m0"] for r in body["margins"]["columns"]["rows"]} == {
        "cash": 3,
        "transfer": 2,
    }


def test_a_worked_out_percent_exports_as_a_percent(workspace, sales):
    from apps.exports.cells import result_cell

    column = {"key": "c0", "type": "percent", "role": "measure", "agg": "calc"}
    assert result_cell(column, "0.2941", tz="Africa/Lagos", pretty=True) == "29.41%"
    assert result_cell(column, "0.2941", tz="Africa/Lagos") == "0.2941"
