import json
from decimal import Decimal

import httpx
import jsonschema
import pytest

from apps.ai.client import BudgetExceeded, UsageSink, ask_json
from apps.ai.evaluation.runner import load_cases
from apps.ai.models import AIUsage
from apps.ai.pricing import cost_usd
from apps.ai.proposal import PROPOSAL_JSON_SCHEMA, Proposal, SourceSheet, build_ssd
from apps.ai.providers import (
    BadOutput,
    FakeProvider,
    JsonRequest,
    ProviderError,
    ProviderRefused,
    override_provider,
)
from apps.ai.providers.gemini import GeminiProvider
from apps.ai.qa import QA_JSON_SCHEMA, QAReport
from apps.schema_registry.ssd import parse_ssd

REQUEST = JsonRequest(purpose="proposal", system="sys", prompt="hello", schema={"type": "object"})


def gemini_with(handler) -> tuple[GeminiProvider, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    provider = GeminiProvider(
        api_key="test-key", model="gemini-3.5-flash", transport=httpx.MockTransport(record)
    )
    return provider, seen


def ok_body(data, **usage) -> dict:
    return {
        "candidates": [
            {
                "content": {"parts": [{"text": json.dumps(data)}], "role": "model"},
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20, **usage},
        "modelVersion": "gemini-3.5-flash",
    }


def test_gemini_request_shape_and_key_in_header_only():
    provider, seen = gemini_with(
        lambda r: httpx.Response(200, json=ok_body({"a": 1}, thoughtsTokenCount=5))
    )
    result = provider.generate_json(REQUEST)
    assert result.data == {"a": 1}
    assert (result.input_tokens, result.output_tokens) == (100, 25)
    request = seen[0]
    assert request.url.path.endswith("/models/gemini-3.5-flash:generateContent")
    assert "test-key" not in str(request.url)
    assert request.headers["x-goog-api-key"] == "test-key"
    body = json.loads(request.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "sys"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseJsonSchema"] == {"type": "object"}


@pytest.mark.parametrize(
    ("response", "error", "retryable"),
    [
        (httpx.Response(429, json={"error": {"message": "quota"}}), ProviderError, True),
        (httpx.Response(500, text="boom"), ProviderError, True),
        (httpx.Response(400, json={"error": {"message": "bad"}}), ProviderError, False),
        (
            httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}),
            ProviderRefused,
            False,
        ),
        (
            httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY", "content": {}}]}),
            ProviderRefused,
            False,
        ),
        (
            httpx.Response(
                200,
                json={
                    "candidates": [
                        {"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{"}]}}
                    ]
                },
            ),
            BadOutput,
            False,
        ),
        (
            httpx.Response(
                200,
                json={
                    "candidates": [
                        {"finishReason": "STOP", "content": {"parts": [{"text": "nope"}]}}
                    ]
                },
            ),
            BadOutput,
            True,
        ),
    ],
)
def test_gemini_errors(response, error, retryable):
    provider, _ = gemini_with(lambda r: response)
    with pytest.raises(error) as caught:
        provider.generate_json(REQUEST)
    assert caught.value.retryable is retryable


def test_gemini_needs_a_key():
    with pytest.raises(ProviderError):
        GeminiProvider(api_key="", model="m")


def test_cost_tracking():
    assert cost_usd("gemini-3.5-flash", 1_000_000, 1_000_000) == Decimal("10.500000")
    assert cost_usd("models/gemini-2.5-flash-lite-001", 1_000_000, 0) == Decimal("0.100000")
    # An unknown model is charged at the most expensive known rate, never at zero.
    assert cost_usd("mystery-model", 1_000_000, 0) == Decimal("2.000000")


@pytest.mark.django_db
def test_ask_json_retries_bad_output_then_records_usage(workspace):
    answers = iter([{"verdict": "maybe"}, {"verdict": "accept", "confidence": 0.9}])
    sink = UsageSink(workspace=workspace)
    with override_provider(FakeProvider(lambda r: next(answers), model="gemini-3.5-flash")):
        report = ask_json(REQUEST, QAReport, sink)
    assert report.verdict == "accept"
    rows = list(AIUsage.objects.filter(workspace=workspace).order_by("created_at"))
    assert [r.succeeded for r in rows] == [False, True]
    assert rows[0].error_code == "bad_output"
    assert sink.calls == 2 and sink.cost > 0


@pytest.mark.django_db
def test_ask_json_gives_up_on_permanent_errors(workspace):
    def refuse(request):
        raise ProviderRefused("blocked")

    with override_provider(FakeProvider(refuse)), pytest.raises(ProviderRefused):
        ask_json(REQUEST, QAReport, UsageSink(workspace=workspace))
    assert AIUsage.objects.filter(workspace=workspace).count() == 1


@pytest.mark.django_db
def test_budget_stops_calls(workspace, settings):
    settings.AI_WORKSPACE_BUDGET_USD = 0.01
    AIUsage.objects.create(
        workspace=workspace, purpose="proposal", provider="gemini", model="m", cost_usd="0.02"
    )
    with override_provider(FakeProvider()), pytest.raises(BudgetExceeded):
        ask_json(REQUEST, QAReport, UsageSink(workspace=workspace))


@pytest.mark.parametrize("case", load_cases(), ids=lambda c: c["slug"])
def test_gold_proposals_fit_the_published_schema(case):
    # What we send Gemini as the response schema accepts what a perfect answer looks like.
    jsonschema.validate(case["gold_proposal"], PROPOSAL_JSON_SCHEMA)
    Proposal.model_validate(case["gold_proposal"])


def test_qa_schema_accepts_a_report():
    report = {
        "verdict": "flag",
        "confidence": 0.6,
        "summary": "Check the links.",
        "issues": [
            {
                "severity": "warning",
                "table": "Sales",
                "field": None,
                "message": "x",
                "confidence": 0.7,
            }
        ],
    }
    jsonschema.validate(report, QA_JSON_SCHEMA)
    QAReport.model_validate(report)


def _proposal(**table_overrides) -> Proposal:
    table = {
        "label": "Sales",
        "source_file": "s.csv",
        "source_sheet": "s",
        "one_record_per": "row",
        "fields": [
            {
                "label": "Customer",
                "kind": "link",
                "source_column": "Customer",
                "links_to": "Nobody",
            },
            {"label": "Amount", "kind": "money", "source_column": "Amount"},
            {"label": "Status", "kind": "enum", "source_column": "Status"},
            {"label": "Missing", "kind": "text", "source_column": "Not there"},
            {"label": "Select", "kind": "integer", "source_column": None, "role": "title"},
        ],
        **table_overrides,
    }
    return Proposal.model_validate({"business_summary": "x", "tables": [table], "confidence": 0.9})


def test_build_repairs_and_flags_instead_of_trusting_the_model():
    built = build_ssd(
        _proposal(),
        [SourceSheet(file="s.csv", sheet="s", headers=["Customer", "Amount", "Status"])],
        currency="NGN",
    )
    ssd = parse_ssd(built.document)  # always a valid SSD
    table = ssd.tables[0]
    fields = {f.label: f for f in table.fields}
    assert fields["Customer"].type == "text"  # link to an unknown table kept as text
    assert fields["Amount"].currency == "NGN" and fields["Amount"].scale == 2
    assert fields["Status"].type == "text"  # enum without options
    assert fields["Select"].key == "select_value"  # reserved word avoided
    assert fields["Select"].display_role is None  # "title" doesn't fit an integer
    titles = [f for f in table.fields if f.display_role == "title"]
    assert len(titles) == 1 and titles[0].type == "text"  # one title, chosen by us
    messages = " ".join(f["message"] for f in built.flags)
    assert "Nobody" in messages and "Not there" in messages
    assert {m.column for m in ssd.source_mappings} == {"Customer", "Amount", "Status"}
