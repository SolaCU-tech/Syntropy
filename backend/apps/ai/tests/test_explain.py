"""ADR-34 phase 6: the AI explains rows a worked-out rule doesn't fit; code checks it."""

import json
from unittest import mock

import pytest

import apps.ai.formula_rules as fr
from apps.ai.client import BudgetExceeded, UsageSink
from apps.ai.explain import mismatch_cases
from apps.ai.formula_rules import apply_explanation
from apps.ai.providers import FakeProvider, ProviderError, override_provider
from apps.ai.tests.test_formula_rules import _orders, _orders_build, _sheet, field
from apps.ingestion.pipeline import _explain

HEADERS = ["Order", "Amount", "Paid", "Balance", "Status", "Channel"]
VOID_ZERO = '=IF([Status]="Void",0,[Amount]-[Paid])'


def _paid_in_full_void():
    """Like a cancelled order that was paid back: one void order fits the first rule anyway
    (300 - 300 = 0), so no single value tells the odd rows apart from every fitting row."""
    rows = [
        [f"O{i}", "100", str(i * 10), str(100 - i * 10), ["Open", "Done"][i % 2], "Shop"]
        for i in range(1, 7)
    ]
    rows += [
        ["O7", "300", "300", "0", "Void", "Web"],
        ["O8", "250", "0", "0", "Void", "Shop"],
        ["O9", "150", "0", "0", "Void", "Web"],
    ]
    return rows


def _flagged(rows):
    built = _orders_build(rows)
    flags = [f for f in built.flags if f.get("kind") == "rule_mismatch"]
    assert len(flags) == 1
    return built, flags[0]


def _try(built, flag, formula, reason="void orders owe nothing"):
    sources = [_sheet("Orders", HEADERS, flag["_rows"])]
    return apply_explanation(
        built.document, built.plan, sources, flag, formula, reason, currency="NGN"
    )


@pytest.fixture
def flagged():
    rows = _paid_in_full_void()
    built, flag = _flagged(rows)
    flag["_rows"] = rows
    return built, flag


def test_the_flag_carries_what_the_ai_needs(flagged):
    _built, flag = flagged
    assert flag["sheet"] == "Orders" and flag["column"] == "Balance"
    assert flag["formula"] == "=[Amount]-[Paid]"
    assert flag["rows"] == [9, 10] and flag["checked"] == 9
    cases = mismatch_cases([flag], [_sheet("Orders", HEADERS, flag["_rows"])])
    case = cases[0]
    assert case["id"] == "r1"
    assert [r["Order"] for r in case["rows_that_disagree"]] == ["O8", "O9"]
    assert case["rows_that_agree"][0]["Order"] == "O1"
    assert case["columns_of_a_few_kinds"]["Status"] == ["Done", "Open", "Void"]
    assert "Order" not in case["columns_of_a_few_kinds"]  # a code, not a kind


def test_an_explanation_every_row_agrees_with_becomes_the_rule(flagged):
    built, flag = flagged
    kept = _try(built, flag, VOID_ZERO)
    assert kept is not None and kept["undoable"] and kept["origin"] == "data"
    assert "void orders owe nothing; we checked it against your 9 rows" in kept["message"]
    rule = field(built.document, "Orders", "Balance")["rule"]
    assert rule["origin"] == "data" and "if" in rule["expr"]


@pytest.mark.parametrize(
    "formula",
    [
        '=IF([Status]="Done",0,[Amount]-[Paid])',  # doesn't fit the void rows
        '=IF(OR([Order]="O8",[Order]="O9"),0,[Amount]-[Paid])',  # names the odd rows
        "=[Balance]",  # reads its own column
        "=[Amount]-[Paid]",  # the same rule again
        "=SUMIF(Orders![Order],[Order],Orders![Balance])",  # a total, not a row rule
        "=[Amount]-",  # can't be read
    ],
)
def test_explanations_that_dont_hold_on_every_row_are_refused(flagged, formula):
    built, flag = flagged
    assert _try(built, flag, formula) is None
    assert "rule" not in field(built.document, "Orders", "Balance")


def test_a_condition_that_holds_on_one_row_is_refused():
    rows = _orders()  # O7 (Void, Web) and O8 (Void, Shop) both hold 0
    with mock.patch.object(fr, "_with_exception", lambda *a, **k: None):
        built, flag = _flagged(rows)
    flag["_rows"] = rows
    one_each = (
        '=IF(AND([Status]="Void",[Channel]="Web"),0,'
        'IF(AND([Status]="Void",[Channel]="Shop"),0,[Amount]-[Paid]))'
    )
    assert _try(built, flag, one_each) is None
    assert _try(built, flag, VOID_ZERO) is not None


def _explain_with(answer, rows):
    built, flag = _flagged(rows)
    provider = FakeProvider({"explain": answer})
    with override_provider(provider):
        transcript = _explain(built, [_sheet("Orders", HEADERS, rows)], "NGN", UsageSink())
    return built, transcript, provider


def test_one_call_turns_the_question_into_an_assumption():
    answer = {"explanations": [{"id": "r1", "formula": VOID_ZERO, "reason": "void owes 0"}]}
    built, transcript, provider = _explain_with(answer, _paid_in_full_void())
    assert [r.purpose for r in provider.requests] == ["explain"]
    assert "<cases>" in provider.requests[0].prompt
    assert '"rows_that_disagree"' in provider.requests[0].prompt
    assert not [f for f in built.flags if f.get("kind") == "rule_mismatch"]
    assert any(a.get("explained") for a in built.assumptions)
    assert transcript == [
        {
            "id": "r1",
            "field": "Orders.Balance",
            "formula": VOID_ZERO,
            "reason": "void owes 0",
            "kept": True,
        }
    ]


@pytest.mark.parametrize(
    "answer",
    [
        {"explanations": []},
        {"explanations": [{"id": "r1", "formula": "", "reason": "typing slips"}]},
        {"explanations": [{"id": "r9", "formula": VOID_ZERO, "reason": "wrong id"}]},
        ProviderError("busy"),
    ],
)
def test_without_a_checked_explanation_the_owner_is_asked_as_before(answer):
    built, _transcript, _provider = _explain_with(answer, _paid_in_full_void())
    assert [f for f in built.flags if f.get("kind") == "rule_mismatch"]


def test_budget_errors_still_stop_the_build():
    with pytest.raises(ProviderError):
        _explain_with(BudgetExceeded("over"), _paid_in_full_void())


def test_no_call_when_every_rule_fits(settings):
    built = _orders_build(_orders())  # the exception is found by code
    provider = FakeProvider({})
    with override_provider(provider):
        _explain(built, [_sheet("Orders", HEADERS, _orders())], "NGN", UsageSink())
    assert provider.requests == []


def test_explanations_can_be_turned_off(settings):
    settings.AI_EXPLAIN_MISMATCHES = False
    built, flag = _flagged(_paid_in_full_void())
    provider = FakeProvider({})
    with override_provider(provider):
        assert _explain(built, [], "NGN", UsageSink()) == []
    assert provider.requests == [] and flag in built.flags
    json.dumps(flag)  # the flag stays storable
