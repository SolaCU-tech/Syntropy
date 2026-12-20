"""The golden scorecard (ADR-34): is each change asking the owner less and getting more right?

For every case it counts:

- ``questions``: must-decide review questions the owner was shown;
- ``assumptions``: choices the design made and listed as undoable assumptions;
- ``unexpected_questions`` / ``missed_questions``: questions the case didn't expect, and
  expected questions that weren't asked;
- ``wrong_values``: record values that differ from the spreadsheet;
- ``silent_wrong_values``: the wrong values in fields the review never asked about, which
  the owner would only find by hand. ADR-34's target is 0;
- ``design_calls``, ``design_cost_usd``, ``design_seconds``: what designing the workspace
  took (replayed runs cost nothing and are quick; live runs show the real figures).

``scorecard.json`` beside this file is the baseline: the question count of each case when
ADR-34 began. ADR-34 promises owners are asked fewer questions, not more, so the golden test
fails when a case asks more than its baseline. A case with no baseline (a new case) is
measured but not held to one until ``run_golden --save-baseline`` writes it.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .harness import Result, Run

BASELINE_PATH = Path(__file__).resolve().parent / "scorecard.json"

COLUMNS = [
    ("questions", "Questions"),
    ("assumptions", "Assumptions"),
    ("unexpected_questions", "Unexpected"),
    ("missed_questions", "Missed"),
    ("wrong_values", "Wrong values"),
    ("silent_wrong_values", "Silent wrong"),
    ("design_calls", "AI calls"),
    ("design_cost_usd", "Cost (USD)"),
    ("design_seconds", "Seconds"),
]


def finish_score(run: Run) -> None:
    """Fill in the scores that need the whole run: wrong values and AI usage."""
    from apps.ai.models import AIUsage

    r = run.result
    s = r.score
    for key in ("questions", "assumptions", "unexpected_questions", "missed_questions"):
        s.setdefault(key, 0)
    s["wrong_values"] = sum(r.wrong_values.values())
    s["silent_wrong_values"] = sum(
        n
        for (table, field), n in r.wrong_values.items()
        if (table, field) not in r.asked and (table, "") not in r.asked
    )
    usage = AIUsage.objects.filter(workspace_id=run.ws).exclude(purpose="ask")
    s["design_calls"] = usage.count()
    cost = sum((u.cost_usd for u in usage), Decimal(0))
    s["design_cost_usd"] = str(cost.quantize(Decimal("0.0001")))
    s.setdefault("design_seconds", 0.0)


def load_baseline() -> dict[str, dict[str, Any]]:
    if not BASELINE_PATH.exists():
        return {}
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def save_baseline(results: list[Result]) -> None:
    baseline = load_baseline()
    for result in results:
        baseline[result.slug] = {
            key: result.score.get(key, 0)
            for key in ("questions", "assumptions", "wrong_values", "silent_wrong_values")
        }
    text = json.dumps(dict(sorted(baseline.items())), indent=1)
    BASELINE_PATH.write_text(text + "\n", encoding="utf-8")


def over_baseline(result: Result) -> str | None:
    """A problem when the case asks the owner more questions than its baseline."""
    base = load_baseline().get(result.slug)
    if base is None:
        return None
    # Questions the case lists as optional (correct when a design raises them) don't count.
    asked = result.score.get("questions", 0) - result.score.get("optional_questions", 0)
    if asked > base["questions"]:
        return (
            f"The review asks {asked} questions, more than the baseline of "
            f"{base['questions']} (ADR-34: owners are asked fewer questions, not more)"
        )
    return None


def table(results: list[Result]) -> str:
    """The scorecard as a Markdown table, with the baseline's questions beside each case."""
    baseline = load_baseline()
    head = ["Case", *(label for _, label in COLUMNS), "Baseline questions"]
    lines = ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head)]
    for r in results:
        base = baseline.get(r.slug, {}).get("questions", "")
        cells = [r.slug, *(str(r.score.get(key, "")) for key, _ in COLUMNS), str(base)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)
