"""AI cost in Settings, the daily Ask quota and request rate limits (spec sections 15 and 18)."""

from decimal import Decimal

import pytest
from rest_framework.throttling import ScopedRateThrottle

from apps.ai.models import AIUsage
from apps.ai.providers import FakeProvider, override_provider
from apps.ai.tests.test_ask import answer
from apps.storage.testing import SALES

pytestmark = pytest.mark.django_db


def ws(workspace, path):
    return f"/api/workspaces/{workspace.id}/{path}"


def usage(workspace, purpose, cost):
    return AIUsage.objects.create(
        workspace=workspace, purpose=purpose, provider="fake", model="m", cost_usd=Decimal(cost)
    )


def test_usage_by_purpose_for_managers_only(workspace, owner, add_member, client_for):
    usage(workspace, "proposal", "0.0100")
    usage(workspace, "ask", "0.0020")
    usage(workspace, "ask", "0.0030")
    body = client_for(owner).get(ws(workspace, "ai-usage/")).data
    lines = {line["purpose"]: line for line in body["this_month"]}
    assert lines["ask"]["calls"] == 2 and lines["ask"]["label"] == "Ask"
    assert Decimal(lines["ask"]["cost_usd"]) == Decimal("0.0050")
    assert Decimal(body["month_cost_usd"]) == Decimal("0.0150")
    assert body["ask_today"] == 2
    assert body["ask_per_day"] > 0 and body["builds_per_day"] > 0
    assert client_for(add_member("editor")).get(ws(workspace, "ai-usage/")).status_code == 403


def test_ask_stops_at_the_daily_quota(store, workspace, owner, client_for, settings):
    settings.ASK_QUESTIONS_PER_DAY = 1
    client = client_for(owner)
    with override_provider(FakeProvider({"ask": answer()})):
        first = client.post(ws(workspace, "ask/"), {"question": "Sales?"}, format="json")
        assert first.status_code == 200, first.data
        second = client.post(ws(workspace, "ask/"), {"question": "Sales?"}, format="json")
    assert second.status_code == 429
    assert second.data["code"] == "ask_quota"


def test_query_requests_are_rate_limited(store, workspace, owner, client_for, monkeypatch):
    monkeypatch.setitem(ScopedRateThrottle.THROTTLE_RATES, "query", "2/hour")
    client = client_for(owner)
    body = {"query": {"table": SALES, "measures": [{"agg": "count"}]}}
    codes = [client.post(ws(workspace, "query/"), body, format="json").status_code for _ in "abc"]
    assert codes == [200, 200, 429]
