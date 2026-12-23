"""Golden workbooks end to end: every case must come out exactly as its spreadsheet says."""

from datetime import date
from pathlib import Path

import pytest

from apps.golden.harness import case_slugs, journey, load_case

pytestmark = [pytest.mark.django_db, pytest.mark.golden]


@pytest.mark.parametrize("slug", case_slugs())
def test_golden_case(slug):
    result = journey(load_case(slug))
    assert not result.problems, result.summary()
    assert no_unusual_days() == []


def no_unusual_days() -> list:
    """No golden workbook has an unusual day planted, so none may be found on any day of
    its records (a false alarm would be a card telling the owner to worry for nothing)."""
    from datetime import timedelta

    from apps.insights import anomalies
    from apps.insights.services import context
    from apps.tenancy.models import Workspace

    ctx = context(Workspace.objects.latest("created_at"))
    found = []
    for table, money, when, done in anomalies.money_tables(ctx.ssd) if ctx else []:
        totals, _ = anomalies.daily(
            ctx, table, money, when, done, date(2000, 1, 1), date(2100, 1, 1)
        )
        if not totals:
            continue
        first, last = min(totals), max(totals)
        ctx.today = last + timedelta(days=1)
        days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        found += [(c.series.table.label, c.day) for c in anomalies.candidates(ctx, days=days)]
    return found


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


def test_preorder_comes_out_right_from_a_careless_design():
    """The design Sola's run came back with on 23 December: plain choices ("Paid", "Unpaid")
    beside the file's codes, and nothing said about ripe and unripe. The checks put both
    right, so the workspace is the one the careful design gives, with nothing left for the
    Suggestions feed to split."""
    from apps.changes import arrange
    from apps.tenancy.models import Workspace

    case = load_case("preorder")
    orders = case.proposal["tables"][1]
    orders["fields"] = [f for f in orders["fields"] if not f.get("count_word")]
    payment = next(f for f in orders["fields"] if f["label"] == "Payment")
    payment.update(options=["Paid", "Unpaid"], option_labels=None)
    result = journey(case)
    assert not result.problems, result.summary()
    workspace = Workspace.objects.latest("created_at")
    assert not [i for i in arrange.ideas(workspace) if i["source"] == "detector:counts"]
