"""Run the golden workbooks outside pytest: ``python manage.py run_golden``.

Replays the recorded AI answers by default (the same run CI does). ``--live`` asks the AI
provider configured in .env (AI_PROVIDER, GEMINI_API_KEY) for the design and every Ask
question instead, and scores its answers against the same expected values. It costs AI calls
(about 2 per case plus 1 per Ask question). ``--record`` (with ``--live``) saves the AI's new
design as the case's recording, for when a prompt change makes the old one out of date.
``--scorecard`` prints the scorecard (ADR-34: questions asked, wrong values, AI calls) as a
Markdown table; ``--save-baseline`` writes each case's question count as its new baseline.
``--holdout`` runs the held-out cases (``apps/golden/holdout``), which nothing is tuned on.

Nothing is kept: each case runs inside a database transaction that is rolled back.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.golden import scorecard
from apps.golden.harness import CASES_DIR, case_slugs, journey, load_case


class _Rollback(Exception):
    pass


class Command(BaseCommand):
    help = (
        "Run the golden workbooks end to end and list every difference from the expected answers."
    )

    def add_arguments(self, parser):
        parser.add_argument("cases", nargs="*", help="Case names (default: all).")
        parser.add_argument("--live", action="store_true", help="Ask the configured AI.")
        parser.add_argument(
            "--record", action="store_true", help="With --live: save the AI's design."
        )
        parser.add_argument(
            "--holdout",
            action="store_true",
            help="Run the held-out cases (ADR-34) instead of the CI cases.",
        )
        parser.add_argument(
            "--scorecard", action="store_true", help="Print the scorecard as a Markdown table."
        )
        parser.add_argument(
            "--save-baseline",
            action="store_true",
            help="Save each case's question count as its baseline (scorecard.json).",
        )

    def handle(self, *args, **opts):
        holdout = opts["holdout"]
        known = case_slugs(holdout=holdout)
        slugs = opts["cases"] or known
        unknown = sorted(set(slugs) - set(known))
        if unknown:
            raise CommandError(f"No such case: {', '.join(unknown)} (have {known})")
        if opts["record"] and not opts["live"]:
            raise CommandError("--record saves what the live AI said: add --live.")
        failed = 0
        results = []
        for slug in slugs:
            case = load_case(slug, holdout=holdout)
            result = None
            try:
                with transaction.atomic():
                    result = journey(case, live=opts["live"])
                    raise _Rollback
            except _Rollback:
                pass
            except Exception as exc:  # noqa: BLE001 - one broken case shouldn't hide the rest
                failed += 1
                self.stdout.write(self.style.ERROR(f"{slug}: stopped: {exc}"))
                continue
            results.append(result)
            if result.problems:
                failed += 1
                self.stdout.write(self.style.ERROR(result.summary()))
            else:
                self.stdout.write(self.style.SUCCESS(result.summary()))
            if opts["record"] and result.recorded.get("proposal"):
                if holdout:
                    # A held-out case keeps its reference design; never record over it.
                    continue
                path = CASES_DIR / slug / "proposal.json"
                text = json.dumps(result.recorded["proposal"], indent=1, ensure_ascii=False)
                path.write_text(text + "\n", encoding="utf-8")
                # The AI's read-only checks and explanations (ADR-34), replayed.
                for name in ("investigate", "qa_checks", "explain"):
                    rounds = result.recorded.get(name) or []
                    extra = CASES_DIR / slug / f"{name}.json"
                    if rounds:
                        extra.write_text(
                            json.dumps(rounds, indent=1, ensure_ascii=False) + "\n",
                            encoding="utf-8",
                        )
                    elif extra.exists():
                        extra.unlink()
                self.stdout.write(f"  saved the AI's design to {path}")
        if opts["scorecard"] or opts["save_baseline"]:
            self.stdout.write("")
            self.stdout.write(scorecard.table(results))
        if opts["save_baseline"]:
            scorecard.save_baseline(results)
            self.stdout.write(f"Saved the baseline to {scorecard.BASELINE_PATH}")
        self.stdout.write(f"{len(slugs) - failed} of {len(slugs)} cases passed.")
        if failed:
            raise CommandError(f"{failed} case(s) differ from the expected answers.")
