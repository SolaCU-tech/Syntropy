"""The scorecard (ADR-34): counts, the question baseline, and the held-out cases."""

import json

from apps.golden import scorecard
from apps.golden.harness import HOLDOUT_DIR, Result, case_slugs, load_case


def _result(slug, **score):
    r = Result(slug)
    r.score.update(score)
    return r


def test_more_questions_than_the_baseline_is_a_problem(tmp_path, monkeypatch):
    path = tmp_path / "scorecard.json"
    path.write_text(json.dumps({"shop": {"questions": 1}}))
    monkeypatch.setattr(scorecard, "BASELINE_PATH", path)
    assert scorecard.over_baseline(_result("shop", questions=1)) is None
    assert scorecard.over_baseline(_result("shop", questions=0)) is None
    assert "more than the baseline of 1" in scorecard.over_baseline(_result("shop", questions=2))
    # A case with no baseline yet is measured, not held to one.
    assert scorecard.over_baseline(_result("new", questions=9)) is None


def test_save_baseline_keeps_other_cases(tmp_path, monkeypatch):
    path = tmp_path / "scorecard.json"
    path.write_text(json.dumps({"clinic": {"questions": 0}}))
    monkeypatch.setattr(scorecard, "BASELINE_PATH", path)
    scorecard.save_baseline([_result("shop", questions=2, assumptions=5)])
    saved = json.loads(path.read_text())
    assert saved["clinic"] == {"questions": 0}
    assert saved["shop"]["questions"] == 2 and saved["shop"]["assumptions"] == 5


def test_table_lists_each_case_with_its_baseline(tmp_path, monkeypatch):
    path = tmp_path / "scorecard.json"
    path.write_text(json.dumps({"shop": {"questions": 3}}))
    monkeypatch.setattr(scorecard, "BASELINE_PATH", path)
    text = scorecard.table([_result("shop", questions=1, silent_wrong_values=0)])
    assert text.splitlines()[0].startswith("| Case | Questions")
    assert text.splitlines()[-1].startswith("| shop | 1 |") and text.endswith("| 3 |")


def test_every_case_has_a_baseline():
    baseline = scorecard.load_baseline()
    for slug in case_slugs() + case_slugs(holdout=True):
        assert slug in baseline, f"run: manage.py run_golden {slug} --save-baseline"


def test_held_out_cases_are_kept_apart_from_ci():
    held = case_slugs(holdout=True)
    assert held and not set(held) & set(case_slugs())
    case = load_case(held[0], holdout=True)
    assert case.dir.parent == HOLDOUT_DIR and case.expected["tables"]


def test_recorded_checks_replay_round_by_round():
    from apps.golden.harness import _rounds

    answer = _rounds([{"checks": [{"id": "c1"}]}])
    assert answer() == {"checks": [{"id": "c1"}]}
    assert answer() == {"checks": [], "done": True}
