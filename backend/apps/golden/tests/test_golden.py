"""Golden workbooks end to end: every case must come out exactly as its spreadsheet says."""

from pathlib import Path

import pytest

from apps.golden.harness import case_slugs, journey, load_case

pytestmark = [pytest.mark.django_db, pytest.mark.golden]


@pytest.mark.parametrize("slug", case_slugs())
def test_golden_case(slug):
    result = journey(load_case(slug))
    assert not result.problems, result.summary()


LIVE = Path(__file__).parent / "data" / "live"


@pytest.mark.parametrize("run", sorted(p.name for p in LIVE.iterdir()))
def test_saved_live_runs_replay_clean(run):
    """Sola's live Gemini runs (design, checks and explanations), replayed: however the AI
    names and shapes the tables, the values must come out right with no extra questions.
    13 Dec: one Clients table per name, split by the backend (ADR-35). 20 Dec: the AI split
    Clients itself, and marked dates unique and every field required. Its Ask queries are
    replayed too (ask.json), except "How many clients still owe on a credit sale?": it counted
    Overdue credit sales (1) instead of those with a balance (3), which the Ask prompt now
    rules out."""
    from apps.golden.harness import with_design
    from apps.golden.patches import patches_off

    case = with_design(load_case(run.split("-", 1)[0]), LIVE / run)
    with patches_off():
        result = journey(case)
    assert not result.problems, result.summary()
    assert result.score["questions"] == 0


def test_preorder_counts_in_words_become_a_suggestion():
    """After setup, the Suggestions feed offers Ripe and Unripe as number fields from the
    orders' details ("5 ripe 5 unripe"). Prices written in text ("jar. 6800", "Paid 7k
    each", "2k deposit") mean different things on each row, so they stay text."""
    from apps.changes import arrange
    from apps.tenancy.models import Workspace

    result = journey(load_case("preorder"))
    assert not result.problems, result.summary()
    workspace = Workspace.objects.latest("created_at")
    counts = [i for i in arrange.ideas(workspace) if i["source"] == "detector:counts"]
    assert len(counts) == 1
    added = [(op["field"]["label"], len(op["fill"])) for op in counts[0]["operations"]]
    assert added == [("Ripe", 3), ("Unripe", 3)]
