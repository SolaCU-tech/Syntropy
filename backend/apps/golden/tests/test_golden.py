"""Golden workbooks end to end: every case must come out exactly as its spreadsheet says."""

import pytest

from apps.golden.harness import case_slugs, journey, load_case

pytestmark = [pytest.mark.django_db, pytest.mark.golden]


@pytest.mark.parametrize("slug", case_slugs())
def test_golden_case(slug):
    result = journey(load_case(slug))
    assert not result.problems, result.summary()


def test_apexhaul_cancelled_waybills_explained_without_the_special_case():
    """ADR-34 phase 6 gate: with the PR 38 exception search switched off, the AI's checked
    explanation (replayed here) gives the same rule and no question."""
    from unittest import mock

    import apps.ai.formula_rules as fr

    case = load_case("apexhaul")
    case.explain = {
        "explanations": [
            {
                "id": "r1",
                "formula": '=IF([Waybill status]="Cancelled",0,'
                "[Net freight revenue]-[Amount paid])",
                "reason": "cancelled waybills owe nothing",
            }
        ]
    }
    with mock.patch.object(fr, "_with_exception", lambda *a, **k: None):
        result = journey(case)
    assert not result.problems, result.summary()
    assert result.score["questions"] == 0
