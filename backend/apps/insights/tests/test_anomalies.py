"""Unusual days: code finds them and their numbers; the AI only judges and explains."""

import random
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.test import override_settings

from apps.ai.providers import FakeProvider, ProviderError, override_provider
from apps.insights import anomalies
from apps.insights.detectors import Context, unusual_days
from apps.insights.models import AnomalyReview
from apps.insights.services import refresh
from apps.query.engine import run_query
from apps.query.spec import QuerySpec
from apps.storage.testing import CUSTOMERS, PRODUCTS, SALES, customer_values, product_values

pytestmark = pytest.mark.django_db

TODAY = date(2025, 6, 20)  # a Friday
WEEKS = 13


def make_shop(store, owner, *, plant=None, seed=3, pattern=None):
    """Thirteen weeks of ordinary trading: 4 to 7 sales a day (2 or 3 on Sundays) of
    ₦2,000 to ₦6,000. ``plant`` changes chosen days: {day: "spike" | "empty"}."""
    rng = random.Random(seed)  # noqa: S311
    plant = plant or {}
    customers = [store.create(CUSTOMERS, customer_values(i), actor=owner) for i in range(8)]
    products = [store.create(PRODUCTS, product_values(i), actor=owner) for i in range(3)]
    day = TODAY - timedelta(weeks=WEEKS)
    while day < TODAY:
        what = plant.get(day)
        n = 0 if what == "empty" else rng.randint(2, 3) if day.weekday() == 6 else rng.randint(4, 7)
        for _ in range(n):
            amount = Decimal(rng.randint(20, 60) * 100)
            if pattern == "growth":  # trade grows by half over the thirteen weeks
                done = (day - (TODAY - timedelta(weeks=WEEKS))).days / (WEEKS * 7)
                amount = (amount * Decimal(1 + done / 2)).quantize(Decimal(1))
            if pattern == "month_end" and (day + timedelta(days=1)).day == 1:
                amount *= 3  # month-end bulk buying, every month
            sale(store, owner, day, customers[rng.randrange(8)], products[rng.randrange(3)], amount)
        if what == "spike":
            sale(store, owner, day, customers[0], products[0], Decimal(90000))
        day += timedelta(days=1)
    return customers


def sale(store, owner, day, customer, product, amount, status="paid"):
    store.create(
        SALES,
        {
            "fld_sale_date": day.isoformat(),
            "fld_sale_customer": str(customer.id),
            "fld_sale_product": str(product.id),
            "fld_sale_quantity": 1,
            "fld_sale_unit_price": f"{amount:.2f}",
            "fld_sale_total_amount": f"{amount:.2f}",
            "fld_sale_amount_paid": f"{amount:.2f}",
            "fld_sale_payment_status": status,
        },
        actor=owner,
    )


def ctx(store, today=TODAY):
    return Context(store.workspace, store.schema.ssd, today)


def every_day(today=TODAY):
    """All days with twelve weeks of history before them: for checking false alarms."""
    first = today - timedelta(weeks=WEEKS) + timedelta(weeks=anomalies.LOOKBACK_WEEKS)
    return [first + timedelta(days=i) for i in range((today - first).days)]


def good_answer(request):
    import json

    days = json.loads(request.prompt)["days"]
    return {
        "days": [
            {"id": d["id"], "show": True, "sentence": "{day} was busy: {total} against {typical}."}
            for d in days
        ]
    }


SPIKE = TODAY - timedelta(days=2)
EMPTY = TODAY - timedelta(days=4)  # a Monday


def test_ordinary_trading_raises_no_alarm(store, owner):
    make_shop(store, owner)
    assert anomalies.candidates(ctx(store), days=every_day()) == []


def test_a_planted_spike_and_an_empty_day_are_found_with_their_numbers(store, owner):
    make_shop(store, owner, plant={SPIKE: "spike", EMPTY: "empty"})
    c = ctx(store)
    found = {x.day: x for x in anomalies.candidates(c, days=every_day())}
    assert set(found) == {SPIKE, EMPTY}
    spike, empty = found[SPIKE], found[EMPTY]
    assert spike.high and not empty.high
    assert empty.total == 0 and empty.count == 0

    # Every number is the same as a direct query of that day.
    direct = run_query(
        store.workspace,
        QuerySpec.model_validate(
            {
                "table": SALES,
                "where": {"all": anomalies._day_filter(spike)},
                "measures": [{"agg": "sum", "field": "fld_sale_total_amount"}, {"agg": "count"}],
            }
        ),
        today=TODAY,
    )
    assert Decimal(str(direct.rows[0]["m0"])) == spike.total
    assert direct.rows[0]["m1"] == spike.count

    anomalies.gather(c, spike)
    ids = {e["id"] for e in spike.evidence}
    assert "biggest" in ids  # the ₦90,000 sale
    assert spike.numbers["biggest"]["text"] == "₦90,000"
    customer = next(
        e for e in spike.evidence if e["id"].startswith("g") and "Customer" in e["says"]
    )
    assert spike.names[customer["placeholders"][0]] == "Customer 0"
    # The AI sees no names or amounts: only labels, shares and placeholders.
    assert "Customer 0" not in str(spike.evidence)
    assert "90,000" not in str(spike.evidence)


def test_the_ai_judges_and_explains_and_is_asked_once(store, owner):
    make_shop(store, owner, plant={SPIKE: "spike"})
    fake = FakeProvider(good_answer)
    with override_provider(fake):
        cards = [f for f in unusual_days(ctx(store))]
        assert len(cards) == 1
        card = cards[0]
        assert card.by_ai
        assert card.sentence().startswith("Wednesday 18 Jun was busy: ₦")
        assert "Customer 0" not in fake.requests[0].prompt
        assert "90000" not in fake.requests[0].prompt and "90,000" not in fake.requests[0].prompt
        unusual_days(ctx(store))
    assert len(fake.requests) == 1  # the second night reuses the judgement
    assert AnomalyReview.objects.filter(workspace=store.workspace).count() == 1


def test_a_day_the_ai_calls_ordinary_is_not_shown(store, owner):
    make_shop(store, owner, plant={SPIKE: "spike"})

    def ordinary(request):
        answer = good_answer(request)
        answer["days"][0]["show"] = False
        return answer

    with override_provider(FakeProvider(ordinary)):
        assert unusual_days(ctx(store)) == []


@pytest.mark.parametrize(
    "sentence",
    [
        "{day} was busy with 3 big sales.",  # a number of its own
        "Sales were busy.",  # no {day}
        "{day} {total} {total}.",  # twice
        "{day} brought {secret}.",  # not offered
    ],
)
def test_a_sentence_that_fails_the_check_falls_back_to_codes_own(store, owner, sentence):
    make_shop(store, owner, plant={SPIKE: "spike"})

    def answer(request):
        out = good_answer(request)
        out["days"][0]["sentence"] = sentence
        return out

    with override_provider(FakeProvider(answer)):
        (card,) = unusual_days(ctx(store))
    assert not card.by_ai
    assert "One record alone was ₦90,000" in card.sentence()


def test_without_the_ai_every_candidate_shows_with_a_plain_sentence(store, owner):
    make_shop(store, owner, plant={EMPTY: "empty"})
    with override_provider(FakeProvider({"anomaly_review": ProviderError("quota")})):
        (card,) = unusual_days(ctx(store))
    assert card.sentence() == (
        "No sales were recorded on Monday 16 Jun; a usual Monday brings "
        f"{card.numbers['typical']['text']}. Were they entered?"
    )
    with override_settings(ANOMALY_AI=False), override_provider(FakeProvider({})):
        assert len(unusual_days(ctx(store))) == 1


def test_cards_appear_on_refresh(store, owner):
    make_shop(store, owner, plant={SPIKE: "spike"})
    with override_provider(FakeProvider(good_answer)):
        cards = [c for c in refresh(store.workspace, TODAY) if c.kind == "unusual_day"]
    assert len(cards) == 1
    assert cards[0].phrased
    assert cards[0].link["table"] == "sales"


def test_steady_growth_raises_no_alarm(store, owner):
    make_shop(store, owner, pattern="growth", seed=5)
    assert anomalies.candidates(ctx(store), days=every_day()) == []


def test_a_regular_month_end_rush_is_found_with_the_evidence_to_call_it_ordinary(store, owner):
    make_shop(store, owner, pattern="month_end")
    c = ctx(store)
    may_end = date(2025, 5, 31)
    (found,) = anomalies.candidates(c, days=[may_end])
    anomalies.gather(c, found)
    similar = next(e for e in found.evidence if e["id"] == "similar")
    assert "all at the end of a month like this one" in similar["says"]
    assert found.numbers["similar_days"]["value"] == 2  # 31 March and 30 April

    def ordinary(request):
        import json

        day = json.loads(request.prompt)["days"][0]
        assert any("end of a month" in e for e in day["evidence"])
        return {"days": [{"id": day["id"], "show": False, "sentence": "{day} was month end."}]}

    with override_provider(FakeProvider(ordinary)):
        assert unusual_days(Context(store.workspace, store.schema.ssd, date(2025, 6, 2))) == []
