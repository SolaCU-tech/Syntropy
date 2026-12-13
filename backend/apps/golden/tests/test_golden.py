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
    from apps.golden.patches import patches_off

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
    with patches_off():
        result = journey(case)
    assert not result.problems, result.summary()
    assert result.score["questions"] == 0


def test_apexhaul_clients_joined_by_name_keep_every_row():
    """The live AI read Clients as one record per company name (54 of 80 rows), so each
    company took its first branch's broker. Rows that differ are never joined."""
    import copy

    case = load_case("apexhaul")
    proposal = copy.deepcopy(case.proposal)
    clients = next(t for t in proposal["tables"] if t["label"] == "Clients")
    clients["one_record_per"] = "distinct_title"
    for f in clients["fields"]:
        if f.get("role") == "title":
            f["unique"] = True
    case.proposal = proposal
    result = journey(case)
    assert not result.problems, result.summary()
