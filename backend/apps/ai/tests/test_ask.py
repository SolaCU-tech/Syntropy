"""Ask: question -> query AST, checked and run; the evaluation set's gold run."""

import json
from datetime import date

import pytest

from apps.ai.ask import (
    ASK_JSON_SCHEMA,
    ASK_SYSTEM,
    AskContract,
    examples,
    from_ast,
    structure,
    to_ast,
    translate,
)
from apps.ai.evaluation.ask_eval import QUESTIONS, run_ask_eval, same_answer
from apps.ai.models import AIUsage
from apps.ai.providers import FakeProvider, ProviderError, override_provider
from apps.storage.schema import active_schema
from apps.storage.testing import customer_values

pytestmark = pytest.mark.django_db

TODAY = date(2025, 6, 20)


def answer(**over):
    base = {
        "outcome": "answer",
        "interpretation": "Total sale amount this month",
        "title": "Sales this month",
        "table": "tbl_sales",
        "chart": "number",
        "measures": [{"agg": "sum", "field": "fld_sale_total_amount", "via": []}],
        "conditions": [
            {"field": "fld_sale_date", "via": [], "op": "in_period", "value": "this_month"}
        ],
    }
    return {**base, **over}


def test_only_the_structure_goes_to_the_model(store, owner):
    store.create(
        "tbl_customers", {**customer_values(1), "fld_customer_name": "Mama Nkechi"}, actor=owner
    )
    fake = FakeProvider({"ask": answer()})
    with override_provider(fake):
        out = translate(
            store.workspace,
            active_schema(store.workspace),
            "How much this month?",
            today=TODAY,
            timezone="Africa/Lagos",
        )
    assert out.outcome == "answer"
    assert out.query == {
        "table": "tbl_sales",
        "where": {"all": [{"field": "fld_sale_date", "op": "in_period", "value": "this_month"}]},
        "measures": [{"agg": "sum", "field": "fld_sale_total_amount"}],
    }
    prompt = fake.requests[0].prompt
    assert "Mama Nkechi" not in prompt  # no record values
    assert "fld_sale_total_amount" in prompt and "2025-06-20" in prompt
    assert AIUsage.objects.filter(workspace=store.workspace, purpose="ask").count() == 1


def test_a_refused_query_is_retried_once_with_the_reason(store):
    bad = answer(measures=[{"agg": "sum", "field": "fld_customer_name", "via": []}])
    replies = iter([bad, answer()])
    fake = FakeProvider(lambda request: next(replies))
    with override_provider(fake):
        out = translate(
            store.workspace,
            active_schema(store.workspace),
            "q",
            today=TODAY,
            timezone="Africa/Lagos",
        )
    assert out.outcome == "answer"
    assert "refused by the checker" in fake.requests[1].prompt

    fake = FakeProvider({"ask": bad})
    with override_provider(fake):
        out = translate(
            store.workspace,
            active_schema(store.workspace),
            "q",
            today=TODAY,
            timezone="Africa/Lagos",
        )
    assert out.outcome == "cannot_answer" and "query builder" in out.message


def test_clarify_and_cannot_answer(store):
    schema = active_schema(store.workspace)
    clarify = answer(
        outcome="clarify",
        clarify_question="Money or count?",
        options=["Total sale amount", "Number of sales"],
    )
    with override_provider(FakeProvider({"ask": clarify})):
        out = translate(
            store.workspace, schema, "how are sales", today=TODAY, timezone="Africa/Lagos"
        )
    assert (out.outcome, out.options) == ("clarify", ["Total sale amount", "Number of sales"])
    nope = answer(outcome="cannot_answer", missing="expenses", table=None)
    with override_provider(FakeProvider({"ask": nope})):
        out = translate(store.workspace, schema, "rent?", today=TODAY, timezone="Africa/Lagos")
    assert out.message.startswith("You don't track expenses yet")


def test_contract_round_trip_and_schema():
    for item in QUESTIONS:
        if "gold" in item:
            contract = AskContract.model_validate(from_ast(item["gold"]))
            assert to_ast(contract) == item["gold"] | {"table": item["gold"]["table"]}, item["q"]
    assert ASK_JSON_SCHEMA["properties"]["conditions"]["items"]["properties"]["op"]["enum"]
    assert 30 <= len(QUESTIONS) <= 50


def test_examples_and_structure(published_ssd):
    from apps.schema_registry.ssd import SSD

    ssd = SSD.model_validate({**published_ssd, "version": 1, "status": "published"})
    ex = examples(ssd)
    assert "Who owes me the most?" in ex
    assert any("products" in e for e in ex)
    shape = structure(ssd)
    sales = next(t for t in shape["tables"] if t["id"] == "tbl_sales")
    status = next(f for f in sales["fields"] if f["id"] == "fld_sale_payment_status")
    assert status["choices"]["part_paid"]
    link = next(f for f in sales["fields"] if f["id"] == "fld_sale_customer")
    assert link["links_to"] == "tbl_customers"
    customers = next(t for t in shape["tables"] if t["id"] == "tbl_customers")
    assert {"table": "tbl_sales", "link": "fld_sale_customer"} in customers["linked_from"]
    json.dumps(shape)


def test_related_records_in_the_contract(store):
    """A value match with conditions becomes a related condition; a column goes in
    "related" and can be sorted by r0 (ADR-33)."""
    contract = AskContract.model_validate(
        answer(
            table="tbl_customers",
            measures=[],
            conditions=[],
            select=[{"field": "fld_customer_name", "via": []}],
            related=[
                {
                    "use": "condition",
                    "table": "tbl_sales",
                    "link": None,
                    "match_field": "fld_sale_payment_method",
                    "match_to": "fld_customer_area",
                    "conditions": [
                        {"field": "fld_sale_quantity", "via": [], "op": "gt", "value": 2}
                    ],
                    "has": "none",
                    "agg": "count",
                    "field": None,
                },
                {
                    "use": "column",
                    "table": "tbl_sales",
                    "link": "fld_sale_customer",
                    "match_field": None,
                    "has": None,
                    "agg": "sum",
                    "field": "fld_sale_total_amount",
                },
            ],
            order_by=[{"by": "r0", "dir": "desc"}],
        )
    )
    ast = to_ast(contract)
    assert ast["where"] == {
        "all": [
            {
                "related": {
                    "table": "tbl_sales",
                    "on": "fld_sale_payment_method",
                    "to": "fld_customer_area",
                    "where": {"all": [{"field": "fld_sale_quantity", "op": "gt", "value": 2}]},
                },
                "has": "none",
            }
        ]
    }
    assert ast["related"] == [
        {
            "related": {"table": "tbl_sales", "link": "fld_sale_customer"},
            "agg": "sum",
            "field": "fld_sale_total_amount",
        }
    ]
    with override_provider(FakeProvider({"ask": contract.model_dump()})):
        out = translate(
            store.workspace,
            active_schema(store.workspace),
            "customers with their total sales",
            today=TODAY,
            timezone="Africa/Lagos",
        )
    assert out.outcome == "answer"
    assert out.query["related"][0]["field"] == "fld_sale_total_amount"
    assert "linked_from" in ASK_SYSTEM


def test_same_answer():
    cols = [{"key": "g0"}, {"key": "m0"}]
    gold = {
        "columns": cols,
        "rows": [{"g0": {"id": "a"}, "m0": "10.00"}, {"g0": {"id": "b"}, "m0": "5"}],
    }
    extra = {
        "columns": [{"key": "g0"}, {"key": "m0"}, {"key": "m1"}],
        "rows": [
            {"g0": {"id": "b"}, "m0": "5.00", "m1": 1},
            {"g0": {"id": "a"}, "m0": "10", "m1": 2},
        ],
    }
    assert same_answer(gold, extra, ordered=False)
    assert not same_answer(gold, extra, ordered=True)  # wrong order for a top-N
    wrong = {
        "columns": cols,
        "rows": [{"g0": {"id": "a"}, "m0": "11"}, {"g0": {"id": "b"}, "m0": "5"}],
    }
    assert not same_answer(gold, wrong, ordered=False)
    top = {
        "columns": cols,
        "rows": [
            {"g0": {"id": "a"}, "m0": "10"},
            {"g0": {"id": "b"}, "m0": "5"},
            {"g0": {"id": "c"}, "m0": "1"},
        ],
    }
    assert same_answer({**gold, "rows": gold["rows"][:1]}, top, ordered=True)


def test_gold_run_scores_full_marks(db):
    run = run_ask_eval("gold")
    failed = [(r.question, r.note) for r in run.results if not r.passed]
    assert failed == []
    assert run.score == 1.0
    from apps.tenancy.models import Workspace

    assert not Workspace.objects.filter(name="Ask evaluation shop").exists()  # rolled back


def url(workspace, suffix=""):
    return f"/api/workspaces/{workspace.id}/{suffix}"


def test_api(store, owner, workspace, client_for, add_member):
    client = client_for(owner)
    with override_provider(FakeProvider({"ask": answer()})):
        res = client.post(
            url(workspace, "ask/"), {"question": "How much did I sell this month?"}, format="json"
        )
    assert res.status_code == 200
    assert res.data["outcome"] == "answer"
    assert res.data["result"]["columns"][0]["type"] == "money"
    assert res.data["title"] == "Sales this month"
    with override_provider(FakeProvider({"ask": ProviderError("down")})):
        res = client.post(url(workspace, "ask/"), {"question": "x"}, format="json")
    assert res.status_code == 503 and res.data["code"] == "ai_unavailable"
    assert client.post(url(workspace, "ask/"), {"question": ""}, format="json").status_code == 400
    viewer = client_for(add_member("viewer"))
    assert "Who owes me the most?" in viewer.get(url(workspace, "ask/examples/")).data["examples"]


def test_ambiguous_sales_questions_get_both_measures_not_a_question(store):
    """Money first, then the count; enough output room for thinking models (8 Dec 2026)."""
    fake = FakeProvider({"ask": answer()})
    with override_provider(fake):
        translate(
            store.workspace, store.schema, "Sales by month", today=TODAY, timezone="Africa/Lagos"
        )
    request = fake.requests[0]
    assert "don't ask. Give both, money first" in request.system
    assert request.max_output_tokens >= 8192


def test_an_answer_says_when_it_uses_something_else(store, owner, workspace, client_for):
    """'Net profit' answered with what the records hold must say so (Sola, TimberCraft)."""
    note = "Your records have gross profit, not net profit: expenses aren't tracked."
    client = client_for(owner)
    with override_provider(FakeProvider({"ask": answer(substitution=note)})):
        res = client.post(url(workspace, "ask/"), {"question": "My net profit?"}, format="json")
    assert res.status_code == 200 and res.data["substitution"] == note
    with override_provider(FakeProvider({"ask": answer()})):
        res = client.post(url(workspace, "ask/"), {"question": "Sales?"}, format="json")
    assert res.data["substitution"] is None
    assert "substitution" in ASK_SYSTEM
