import copy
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


def test_gemini_is_asked_again_without_a_schema_it_turns_down():
    message = "The specified schema produces a constraint that has too many states for serving."

    def answer(request):
        if "responseJsonSchema" in json.loads(request.content)["generationConfig"]:
            return httpx.Response(400, json={"error": {"message": message}})
        return httpx.Response(200, json=ok_body({"a": 1}))

    provider, seen = gemini_with(answer)
    assert provider.generate_json(REQUEST).data == {"a": 1}
    assert len(seen) == 2
    told = json.loads(seen[1].content)["systemInstruction"]["parts"]
    assert json.dumps(REQUEST.schema) in told[-1]["text"]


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
def test_a_cut_off_answer_is_retried_with_more_room(workspace):
    from apps.ai.providers import Truncated

    sizes = []

    def respond(request):
        sizes.append(request.max_output_tokens)
        if len(sizes) == 1:
            raise Truncated("Gemini's answer was cut off (too long).")
        return {"verdict": "accept", "confidence": 0.9}

    with override_provider(FakeProvider(respond)):
        report = ask_json(REQUEST, QAReport, UsageSink(workspace=workspace))
    assert report.verdict == "accept"
    assert sizes == [REQUEST.max_output_tokens, REQUEST.max_output_tokens * 2]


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
    # (The gold answers predate two answers it now insists on: the owner's requests, and a
    # null for a field with no codes.)
    answer = {"owner_requests": [], **copy.deepcopy(case["gold_proposal"])}
    for table in answer["tables"]:
        for f in table["fields"]:
            f.setdefault("option_labels", None)
    jsonschema.validate(answer, PROPOSAL_JSON_SCHEMA)
    Proposal.model_validate(case["gold_proposal"])


def test_qa_schema_accepts_a_report():
    report = {
        "verdict": "flag",
        "confidence": 0.6,
        "summary": "Check the links.",
        "against_owner": [],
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


def test_build_adds_worked_out_stock():
    """ADR-29: a products table with a stock number, sold through Sales, gets In stock."""
    proposal = Proposal.model_validate(
        {
            "business_summary": "A shop",
            "confidence": 0.9,
            "tables": [
                {
                    "label": "Products",
                    "fields": [
                        {"label": "Name", "kind": "text", "role": "title"},
                        {"label": "Quantity in stock", "kind": "integer", "role": "quantity"},
                    ],
                },
                {
                    "label": "Sales",
                    "fields": [
                        {"label": "Date", "kind": "date", "role": "date"},
                        {"label": "Product", "kind": "link", "links_to": "Products"},
                        {"label": "Quantity", "kind": "integer", "role": "quantity"},
                    ],
                },
            ],
        }
    )
    built = build_ssd(proposal, [], currency="NGN")
    ssd = parse_ssd(built.document)
    products = ssd.tables[0]
    labels = [f.label for f in products.fields]
    assert labels == ["Product ID", "Name", "Stock count", "In stock"]  # ID: nothing unique
    in_stock = products.fields[3]
    assert in_stock.balance is not None and in_stock.balance.start == products.fields[2].id
    (note,) = [a for a in built.assumptions if a["kind"] == "stock_tracking"]
    assert "Added 'In stock' to Products" in note["message"]


# --- Groq (testing provider) ----------------------------------------------------------------

from apps.ai.providers.groq import GroqProvider  # noqa: E402


def groq_with(handler, model="openai/gpt-oss-120b") -> tuple[GroqProvider, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    provider = GroqProvider(
        api_key="test-key",
        model=model,
        reasoning_effort="medium",
        transport=httpx.MockTransport(record),
    )
    return provider, seen


def groq_body(data, finish="stop") -> dict:
    return {
        "model": "openai/gpt-oss-120b",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": json.dumps(data)},
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130},
    }


def test_groq_request_shape_and_key_in_header_only():
    provider, seen = groq_with(lambda r: httpx.Response(200, json=groq_body({"a": 1})))
    result = provider.generate_json(REQUEST)
    assert result.data == {"a": 1}
    assert (result.provider, result.input_tokens, result.output_tokens) == ("groq", 100, 30)
    request = seen[0]
    assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer test-key"
    assert "test-key" not in str(request.url)
    body = json.loads(request.content)
    assert body["model"] == "openai/gpt-oss-120b"
    assert body["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hello"},
    ]
    assert body["max_completion_tokens"] == REQUEST.max_output_tokens
    assert body["reasoning_effort"] == "medium"
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "proposal", "strict": False, "schema": {"type": "object"}},
    }


def test_groq_only_sends_reasoning_effort_to_reasoning_models():
    provider, seen = groq_with(
        lambda r: httpx.Response(200, json=groq_body({})), model="qwen/qwen3.8-27b"
    )
    provider.generate_json(REQUEST)
    assert "reasoning_effort" not in json.loads(seen[0].content)


@pytest.mark.parametrize(
    ("response", "error", "retryable"),
    [
        (httpx.Response(429, json={"error": {"message": "rate limit"}}), ProviderError, True),
        (httpx.Response(503, text="down"), ProviderError, True),
        (httpx.Response(401, json={"error": {"message": "Invalid API Key"}}), ProviderError, False),
        (
            httpx.Response(
                400,
                json={
                    "error": {
                        "message": "Generated JSON does not match",
                        "code": "json_validate_failed",
                    }
                },
            ),
            BadOutput,
            True,
        ),
        (httpx.Response(200, json=groq_body({}, finish="length")), BadOutput, False),
        (httpx.Response(200, json=groq_body({}, finish="content_filter")), ProviderRefused, False),
        (
            httpx.Response(
                200,
                json={"choices": [{"message": {"content": "not json"}, "finish_reason": "stop"}]},
            ),
            BadOutput,
            True,
        ),
    ],
)
def test_groq_failures(response, error, retryable):
    provider, _ = groq_with(lambda r: response)
    with pytest.raises(error) as caught:
        provider.generate_json(REQUEST)
    assert caught.value.retryable is retryable


def test_groq_needs_a_key():
    with pytest.raises(ProviderError, match="GROQ_API_KEY"):
        GroqProvider(api_key="", model="openai/gpt-oss-120b")


def test_groq_models_are_priced():
    assert cost_usd("openai/gpt-oss-120b", 1_000_000, 1_000_000) == Decimal("1.04")
    assert cost_usd("openai/gpt-oss-20b", 1_000_000, 0) == Decimal("0.17")


def test_groq_is_chosen_by_setting_with_its_own_models(settings):
    from apps.ai.providers import get_provider

    settings.AI_PROVIDER = "groq"
    settings.GROQ_API_KEY = "test-key"
    settings.AI_PROPOSAL_MODEL = "openai/gpt-oss-120b"
    settings.AI_QA_MODEL = "openai/gpt-oss-20b"
    assert isinstance(get_provider("proposal"), GroqProvider)
    assert get_provider("proposal").model == "openai/gpt-oss-120b"
    assert get_provider("qa").model == "openai/gpt-oss-20b"


def test_run_eval_asks_for_the_groq_key(settings):
    from django.core.management import CommandError, call_command

    settings.AI_PROVIDER = "groq"
    settings.GROQ_API_KEY = ""
    with pytest.raises(CommandError, match="GROQ_API_KEY"):
        call_command("run_eval", "--provider", "groq")


# --- Rate limits ----------------------------------------------------------------------------

from apps.ai.providers import RateLimited  # noqa: E402
from apps.ai.providers.base import retry_after_seconds  # noqa: E402


@pytest.mark.parametrize(
    ("headers", "message", "seconds"),
    [
        ({"retry-after": "12"}, "", 12.0),
        ({}, "Rate limit reached ... Please try again in 7.515s. Need more tokens?", 7.515),
        ({}, "Please try again in 1m2.5s.", 62.5),
        ({}, "Please try again in 450ms.", 0.45),
        ({}, "retry in 7s", 7.0),
        ({}, "no hint here", None),
    ],
)
def test_retry_after_is_read_from_the_header_or_the_message(headers, message, seconds):
    assert retry_after_seconds(headers, message) == seconds


def test_groq_429_says_how_long_to_wait():
    message = "Rate limit reached for model `openai/gpt-oss-20b`. Please try again in 7.515s."
    provider, _ = groq_with(lambda r: httpx.Response(429, json={"error": {"message": message}}))
    with pytest.raises(RateLimited) as caught:
        provider.generate_json(REQUEST)
    assert caught.value.retry_after == 7.515


def test_gemini_429_reads_the_retry_delay():
    body = {
        "error": {
            "message": "quota",
            "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "9s"}],
        }
    }
    provider, _ = gemini_with(lambda r: httpx.Response(429, json=body))
    with pytest.raises(RateLimited) as caught:
        provider.generate_json(REQUEST)
    assert caught.value.retry_after == 9.0


def test_rate_limits_wait_as_asked_and_dont_use_up_attempts(monkeypatch, settings):
    import apps.ai.client as client

    settings.AI_RETRY_DELAY_FACTOR = 1.0
    waits: list[float] = []
    monkeypatch.setattr(client.time, "sleep", waits.append)
    answers = [RateLimited("slow down", retry_after=7.5)] * 4 + [{"ok": True}]

    def respond(request):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    from pydantic import BaseModel

    class Ok(BaseModel):
        ok: bool

    with override_provider(FakeProvider(respond)):
        result = ask_json(REQUEST, Ok, UsageSink())
    assert result.ok is True
    assert waits == [8.0, 8.0, 8.0, 8.0]


def test_waits_are_capped_and_counted(monkeypatch, settings):
    import apps.ai.client as client

    settings.AI_RETRY_DELAY_FACTOR = 1.0
    settings.AI_MAX_RETRY_WAIT_SECONDS = 20.0
    waits: list[float] = []
    monkeypatch.setattr(client.time, "sleep", waits.append)
    answers = [
        RateLimited("slow down", retry_after=90),  # asks for too long: capped
        RateLimited("slow down"),  # no hint: short backoff
        ProviderError("server hiccup", retryable=True),
        {"ok": True},
    ]

    def respond(request):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    from pydantic import BaseModel

    class Ok(BaseModel):
        ok: bool

    sink = UsageSink()
    with override_provider(FakeProvider(respond)):
        ask_json(REQUEST, Ok, sink)
    assert waits == [20.0, 4.0, 1.0]
    assert (sink.retries, sink.waited_seconds) == (3, 25.0)


def test_rate_limits_give_up_after_the_extra_retries(monkeypatch, settings):
    import apps.ai.client as client

    monkeypatch.setattr(client.time, "sleep", lambda s: None)
    calls = []

    def respond(request):
        calls.append(1)
        raise RateLimited("slow down", retry_after=1)

    from pydantic import BaseModel

    class Ok(BaseModel):
        ok: bool

    with override_provider(FakeProvider(respond)), pytest.raises(RateLimited):
        ask_json(REQUEST, Ok, UsageSink())
    assert len(calls) == client.MAX_ATTEMPTS + client.RATE_LIMIT_RETRIES
