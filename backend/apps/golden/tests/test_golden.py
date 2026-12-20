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
