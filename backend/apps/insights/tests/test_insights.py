"""Insight detectors, cards and the KPI row. Every number on a card must match a direct
query of the same data (spec section 21)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.test import override_settings

from apps.ai.providers import FakeProvider, override_provider
from apps.insights.detectors import Context, compare_windows, detect
from apps.insights.kpis import kpis
from apps.insights.models import Insight
from apps.insights.phrase import acceptable, phrase
from apps.insights.services import refresh, visible
from apps.query.engine import run_query
from apps.storage.testing import CUSTOMERS, PRODUCTS, SALES, customer_values, product_values

pytestmark = pytest.mark.django_db

TODAY = date(2025, 6, 20)
TOTAL, PAID, STATUS, WHEN = (
    "fld_sale_total_amount",
    "fld_sale_amount_paid",
    "fld_sale_payment_status",
    "fld_sale_date",
)

PLAN = [
    # day, customer, product, total, paid, status
    ("2025-06-02", 0, 0, "10000", "10000", "paid"),
    ("2025-06-05", 1, 0, "8000", "0", "unpaid"),
    ("2025-06-10", 2, 1, "6000", "1000", "part_paid"),
    ("2025-06-15", 0, 0, "4000", "4000", "paid"),
    ("2025-05-03", 3, 1, "5000", "5000", "paid"),
    ("2025-05-10", 4, 2, "3000", "3000", "paid"),
    ("2025-05-25", 5, 2, "1000", "1000", "paid"),
    ("2025-04-25", 1, 1, "2000", "0", "unpaid"),
]


@pytest.fixture
def shop(store, owner):
    customers = [store.create(CUSTOMERS, customer_values(i), actor=owner) for i in range(6)]
    stock = [(2, 5), (50, 10), (0, 5)]
    products = [
        store.create(
            PRODUCTS,
            {
                **product_values(i),
                "fld_product_stock_quantity": on_hand,
                "fld_product_reorder_level": level,
            },
            actor=owner,
        )
        for i, (on_hand, level) in enumerate(stock)
    ]
    for day, c, p, total, paid, status in PLAN:
        store.create(
            SALES,
            {
                WHEN: day,
                "fld_sale_customer": str(customers[c].id),
                "fld_sale_product": str(products[p].id),
                "fld_sale_quantity": 1,
                "fld_sale_unit_price": total,
                TOTAL: total,
                PAID: paid,
                STATUS: status,
            },
            actor=owner,
        )
    return {"customers": customers, "products": products}


def ctx(store):
    return Context(store.workspace, store.schema.ssd, TODAY)


def by_kind(findings):
    out = {}
    for f in findings:
        out.setdefault(f.kind, []).append(f)
    return out


def direct_sum(store, lo, hi, field=TOTAL, extra=()):
    """Sum a field straight from the query engine, written out by hand."""
    result = run_query(
        store.workspace,
        {
            "table": SALES,
            "where": {
                "all": [
                    {"field": WHEN, "op": "gte", "value": lo},
                    {"field": WHEN, "op": "lt", "value": hi},
                    *extra,
                ]
            },
            "measures": [{"agg": "sum", "field": field}],
        },
        today=TODAY,
    )
    return Decimal(result.rows[0]["m0"] or 0)


def test_period_change_matches_a_direct_query(store, shop):
    (card,) = by_kind(detect(ctx(store)))["period_change"]
    now = direct_sum(store, "2025-06-01", "2025-06-21")
    before = direct_sum(store, "2025-05-01", "2025-05-21")
    assert card.numbers["now"]["value"] == f"{now:.2f}" == "28000.00"
    assert card.numbers["before"]["value"] == f"{before:.2f}" == "8000.00"
    assert card.numbers["change"]["text"] == "250%"
    assert card.sentence() == (
        "Sales so far this month come to ₦28,000, up 250% on the same days last month (₦8,000)."
    )
    assert card.link == {
        "table": "sales",
        "filter": {
            "all": [
                {"field": WHEN, "op": "gte", "value": "2025-06-01"},
                {"field": WHEN, "op": "lt", "value": "2025-06-21"},
            ]
        },
    }
    # The stored query reproduces the headline number.
    assert run_query(store.workspace, card.query, today=TODAY).rows[0]["m0"] == "28000.00"
    assert [p["label"] for p in card.chart["points"]][-1] == "2025-06-01"


def test_compare_windows_in_the_first_week_use_whole_months():
    now, prev, label = compare_windows(date(2025, 6, 3))
    assert (now.start, now.end, prev.start, prev.end, label) == (
        date(2025, 5, 1),
        date(2025, 6, 1),
        date(2025, 4, 1),
        date(2025, 5, 1),
        "last month",
    )
    # 31 March: the same days of February stop at the end of February.
    now, prev, _ = compare_windows(date(2025, 3, 31))
    assert prev.end == date(2025, 3, 1)


def test_top_movers(store, shop):
    movers = by_kind(detect(ctx(store)))["top_mover"]
    found = {(f.names["name"], f.key.split(":")[-1]) for f in movers}
    assert found == {("Product 2", "down"), ("Customer 1", "up"), ("Customer 3", "down")}
    rising = next(f for f in movers if f.names["name"] == "Customer 1")
    customer = str(shop["customers"][1].id)
    link = {"field": "fld_sale_customer", "op": "eq", "value": customer}
    now = direct_sum(store, "2025-05-22", "2025-06-21", extra=[link])
    before = direct_sum(store, "2025-04-22", "2025-05-22", extra=[link])
    assert rising.numbers["now"]["value"] == f"{now:.2f}"
    assert rising.numbers["before"]["value"] == f"{before:.2f}"
    assert rising.numbers["change"]["text"] == "300%"


def test_debtors(store, shop):
    (card,) = by_kind(detect(ctx(store)))["debtors"]
    owing = {"field": STATUS, "op": "in", "value": ["unpaid", "part_paid"]}
    total = direct_sum(store, "2000-01-01", "2100-01-01", extra=[owing])
    paid = direct_sum(store, "2000-01-01", "2100-01-01", field=PAID, extra=[owing])
    assert card.numbers["total"]["value"] == f"{total - paid:.2f}" == "15000.00"
    assert card.numbers["count"]["value"] == 2
    assert card.names == {"name": "Customer 1"}
    assert card.numbers["top"]["text"] == "₦10,000"
    assert card.numbers["days"]["value"] == (TODAY - date(2025, 4, 25)).days == 56
    assert card.sentence() == (
        "2 customers owe you ₦15,000. Customer 1 owes the most: ₦10,000. "
        "The oldest unpaid sale is 56 days old."
    )
    assert card.link["filter"]["all"][0]["field"] == STATUS


def test_low_stock_and_concentration(store, shop):
    found = by_kind(detect(ctx(store)))
    (low,) = found["low_stock"]
    assert low.numbers["count"]["value"] == 2
    # In stock is worked out (ADR-29): Product 2 was counted at 0 and has 2 sales since.
    assert low.sentence() == (
        "2 products are at or below their reorder level. Product 2 has 2 more sold than its "
        "last stock count, so it needs a recount."
    )
    assert low.link == {"table": "products", "ordering": "fld_product_in_stock"}
    (share,) = found["concentration"]
    total = direct_sum(store, "2025-03-23", "2025-06-21")
    assert total == Decimal(39000)
    assert share.numbers["share"]["text"] == "77%"  # 30,000 of 39,000
    assert share.names == {"name1": "Customer 0", "name2": "Customer 1", "name3": "Customer 2"}


def test_nothing_to_say_without_records(store):
    assert detect(ctx(store)) == []
    assert [k["key"] for k in kpis(store.workspace, TODAY)] == [
        "revenue",
        "count",
        "owed",
        "low_stock",
    ]


def test_refresh_keeps_dismissals_and_snoozes(store, shop, owner):
    cards = refresh(store.workspace, TODAY)
    assert [c.kind for c in cards][:2] == ["debtors", "low_stock"]  # most useful first
    debt = next(c for c in cards if c.kind == "debtors")
    debt.dismissed_at = debt.updated_at
    debt.save()
    low = next(c for c in cards if c.kind == "low_stock")
    from apps.insights.services import snooze

    snooze(low, 7)
    again = refresh(store.workspace, TODAY)
    kinds = {c.kind for c in again}
    assert "debtors" not in kinds and "low_stock" not in kinds
    assert Insight.objects.filter(workspace=store.workspace).count() == len(cards)
    # A finding that no longer holds is removed (unless it was dismissed).
    later = refresh(store.workspace, TODAY + timedelta(days=200))
    assert "period_change" not in {c.kind for c in later}
    assert visible(store.workspace) == later


def test_kpis_match_direct_queries(store, shop):
    rows = {k["key"]: k for k in kpis(store.workspace, TODAY)}
    assert rows["revenue"]["value"]["value"] == "28000.00"
    assert rows["revenue"]["previous"]["value"] == "8000.00"
    assert rows["revenue"]["change"] == "250.0"
    assert rows["revenue"]["label"] == "Sales this month"
    assert rows["count"]["value"]["value"] == 4 and rows["count"]["previous"]["value"] == 2
    assert rows["owed"]["value"]["value"] == "15000.00"
    assert rows["low_stock"]["value"]["value"] == 2


def test_phrasing_is_checked_for_numbers(store, shop):
    (card,) = by_kind(detect(ctx(store)))["debtors"]
    assert acceptable(
        "You're owed {total} by {count} people; {name} owes {top}. {days}", card.template
    )
    assert not acceptable("{count} owe you {total}. {name} owes {top}.", card.template)  # lost one
    assert not acceptable("{count} owe {total}, {name} {top}, {days} and 3 more", card.template)
    assert not acceptable("{count} {count} {total} {name} {top} {days}", card.template)

    # Off by default: the template sentence, and no AI call.
    assert phrase(store.workspace, card) == (card.sentence(), False)
    good = (
        "Heads up: {count} customers owe you {total}, most of all {name} ({top}); "
        "the oldest is {days} days."
    )
    with override_settings(INSIGHT_PHRASING=True):
        fake = FakeProvider({"insight_phrasing": {"sentence": good}})
        with override_provider(fake):
            sentence, used = phrase(store.workspace, card)
        assert used and "₦15,000" in sentence and "Customer 1" in sentence
        # Only placeholders went to the model: no names, no amounts.
        prompt = fake.requests[0].prompt
        assert "Customer 1" not in prompt and "15,000" not in prompt
        with override_provider(FakeProvider({"insight_phrasing": {"sentence": "They owe ₦99."}})):
            assert phrase(store.workspace, card) == (card.sentence(), False)


def url(workspace, suffix=""):
    return f"/api/workspaces/{workspace.id}/{suffix}"


def test_api(store, shop, owner, workspace, client_for, add_member):
    client = client_for(owner)
    cards = client.post(url(workspace, "insights/refresh/"), format="json")
    assert cards.status_code == 200
    kinds = [c["kind"] for c in cards.data]
    assert "debtors" in kinds and "low_stock" in kinds
    debt = next(c for c in cards.data if c["kind"] == "debtors")
    assert debt["numbers"]["total"]["text"] == "₦15,000"
    assert client.get(url(workspace, "insights/")).data == cards.data

    viewer = client_for(add_member("viewer"))
    assert viewer.get(url(workspace, "insights/")).status_code == 200
    assert viewer.get(url(workspace, "kpis/")).status_code == 200
    assert viewer.post(url(workspace, f"insights/{debt['id']}/dismiss/")).status_code == 403

    snoozed = client.post(
        url(workspace, f"insights/{debt['id']}/snooze/"), {"days": 7}, format="json"
    )
    assert snoozed.status_code == 200
    assert debt["id"] not in [c["id"] for c in client.get(url(workspace, "insights/")).data]
    low = next(c for c in cards.data if c["kind"] == "low_stock")
    assert client.post(url(workspace, f"insights/{low['id']}/dismiss/")).status_code == 200
    assert low["id"] not in [c["id"] for c in client.get(url(workspace, "insights/")).data]
    assert (
        client.post(
            url(workspace, f"insights/{low['id']}/snooze/"), {"days": 3}, format="json"
        ).status_code
        == 400
    )

    owed = next(k for k in client.get(url(workspace, "kpis/")).data if k["key"] == "owed")
    assert owed["value"]["text"] == "₦15,000"
    stranger = client_for(add_member("viewer", "x") and None)
    assert stranger.get(url(workspace, "insights/")).status_code in (401, 403)
