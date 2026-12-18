"""Run the golden workbooks outside pytest: ``python manage.py run_golden``.

Replays the recorded AI answers by default (the same run CI does). ``--live`` asks the AI
provider configured in .env (AI_PROVIDER, GEMINI_API_KEY) for the design and every Ask
question instead, and scores its answers against the same expected values. It costs AI calls
(about 2 per case plus 1 per Ask question). ``--record`` (with ``--live``) saves the AI's new
design as the case's recording, for when a prompt change makes the old one out of date.
``--scorecard`` prints the scorecard (ADR-34: questions asked, wrong values, AI calls) as a
Markdown table; ``--save-baseline`` writes each case's question count as its new baseline.
``--holdout`` runs the held-out cases (``apps/golden/holdout``), which nothing is tuned on.
``--save-design DIR`` (with ``--live``) writes what the AI answered (design, checks,
explanations, and the query the live Ask built for each question) to ``DIR/<case>/``
without touching the recordings, to look at a live run. ``--design DIR`` replays such a saved
design instead of the recording; tables and fields are matched to expected.json by the sheet
and column they read, so a design that names them differently is still checked.
``--patches-off`` switches off the special cases ADR-34 phase 7 may retire (``patches.py``).

Nothing is kept: each case runs inside a database transaction that is rolled back.
"""

from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.golden import scorecard
from apps.golden.harness import CASES_DIR, case_slugs, journey, load_case, with_design
from apps.golden.patches import PATCHES, patches_off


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
            "--save-design",
            metavar="DIR",
            help="With --live: write the AI's answers to DIR/<case>/ (recordings untouched).",
        )
        parser.add_argument(
            "--design",
            metavar="DIR",
            help="Replay the AI's answers saved in DIR/<case>/ by --save-design, instead of "
            "the case's recording.",
        )
        parser.add_argument(
            "--patches-off",
            action="store_true",
            help="Switch off the special cases ADR-34 may retire, to see what still passes.",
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
        if opts["save_design"] and not opts["live"]:
            raise CommandError("--save-design saves what the live AI said: add --live.")
        if opts["design"] and (opts["live"] or opts["record"] or opts["save_baseline"]):
            raise CommandError(
                "--design replays a saved design: drop --live, --record and --save-baseline."
            )
        if opts["patches_off"] and opts["save_baseline"]:
            raise CommandError("The baseline is for the real code: drop --patches-off.")
        if opts["patches_off"]:
            self.stdout.write("Special cases switched off:")
            for name, what in PATCHES.items():
                self.stdout.write(f"  - {name}: {what}")
        failed = 0
        results = []
        for slug in slugs:
            case = load_case(slug, holdout=holdout)
            if opts["design"]:
                folder = Path(opts["design"]) / slug
                if not (folder / "proposal.json").exists():
                    raise CommandError(f"No saved design at {folder / 'proposal.json'}")
                case = with_design(case, folder)
            result = None
            try:
                with transaction.atomic(), ExitStack() as stack:
                    if opts["patches_off"]:
                        stack.enter_context(patches_off())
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
            if opts["save_design"] and result.recorded.get("proposal"):
                folder = Path(opts["save_design"]) / slug
                folder.mkdir(parents=True, exist_ok=True)
                # "ask": the query the live Ask built for each question, to see what it did.
                for name in ("proposal", "investigate", "qa_checks", "explain", "ask"):
                    if result.recorded.get(name):
                        (folder / f"{name}.json").write_text(
                            json.dumps(result.recorded[name], indent=1, ensure_ascii=False) + "\n",
                            encoding="utf-8",
                        )
                self.stdout.write(f"  saved the AI's answers to {folder}")
            if opts["record"] and result.recorded.get("proposal") and not opts["patches_off"]:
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
