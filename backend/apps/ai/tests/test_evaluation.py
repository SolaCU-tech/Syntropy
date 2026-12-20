"""The evaluation set's gold run: our deterministic code must score perfectly on it.

A real model's scores come from `python manage.py run_eval` (the Phase 4 exit gate).
"""

import pytest
from django.core.management import call_command

from apps.ai.evaluation.runner import METRICS, load_cases, markdown_report, run_case, summary


def test_there_are_enough_cases():
    assert len(load_cases()) >= 5  # spec section 21: 5 to 10 messy spreadsheets


@pytest.mark.parametrize("case", load_cases(), ids=lambda c: c["slug"])
def test_gold_answers_score_perfectly(case):
    result = run_case(case, "gold")
    assert result.status == "ready", result.reason
    assert result.scores == dict.fromkeys(METRICS, 1.0), result.notes


def test_a_wrong_answer_scores_lower():
    case = load_cases(["01"])[0]
    wrong = {**case["gold_proposal"], "tables": case["gold_proposal"]["tables"][2:]}  # Sales only
    case = {**case, "gold_proposal": wrong}
    result = run_case(case, "gold")
    assert result.scores["tables"] < 1 and result.scores["relationships"] < 1
    assert any("Missing table: Customers" in n for n in result.notes)
    report = markdown_report([result], provider="gold", models="gold")
    assert "Missing table: Customers" in report
    assert summary([result])["overall"] < 1


def test_command(capsys):
    call_command("run_eval", "--provider", "gold", "--case", "02", "--min-score", "1.0")
    assert "02_ambiguous_dates" in capsys.readouterr().out


def test_a_clearly_related_table_name_still_counts():
    from apps.ai.evaluation.runner import _close, _names

    expected = {"label": "Credit sales", "aliases": ["Debts"]}
    assert _close(_names(expected), "Credit Transactions")
    assert not _close(_names(expected), "Customers")
    # Generic words alone don't make a match.
    assert not _close(_names({"label": "Sales records"}), "Expense records")


def test_the_report_shows_time_taken():
    from apps.ai.evaluation.runner import _duration, markdown_report, run_eval

    results = run_eval("gold", ["01"])
    # Investigation, proposal, QA checks, QA (ADR-34).
    assert results[0].seconds >= 0 and results[0].calls == 4
    report = markdown_report(results, provider="gold", models="gold answers")
    assert "| Time | AI calls |" in report
    assert "Time:" in report and "AI calls." in report
    assert (_duration(12.3), _duration(135), _duration(60)) == ("12s", "2m 15s", "1m 00s")


def test_a_wrong_unique_mark_is_caught():
    """A shared value marked unique is undone by the builder; a repeating phone is kept and
    scored as wrong, so the review asks the owner about it."""
    import copy

    case = load_cases(["10"])[0]
    gold = copy.deepcopy(case["gold_proposal"])
    fields = {f["label"]: f for f in gold["tables"][0]["fields"]}
    fields["Class"]["unique"] = True
    fields["Guardian phone"]["unique"] = True
    result = run_case({**case, "gold_proposal": gold}, "gold")
    assert not any("Class" in n for n in result.notes)
    assert any("Unique rule of Students.Guardian phone" in n for n in result.notes)
    assert result.scores["fields"] < 1
