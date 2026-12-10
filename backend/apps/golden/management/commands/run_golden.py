"""Run the golden workbooks outside pytest: ``python manage.py run_golden``.

Replays the recorded AI answers by default (the same run CI does). ``--live`` asks the AI
provider configured in .env (AI_PROVIDER, GEMINI_API_KEY) for the design and every Ask
question instead, and scores its answers against the same expected values. It costs AI calls
(about 2 per case plus 1 per Ask question). ``--record`` (with ``--live``) saves the AI's new
design as the case's recording, for when a prompt change makes the old one out of date.

Nothing is kept: each case runs inside a database transaction that is rolled back.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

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

    def handle(self, *args, **opts):
        slugs = opts["cases"] or case_slugs()
        unknown = sorted(set(slugs) - set(case_slugs()))
        if unknown:
            raise CommandError(f"No such case: {', '.join(unknown)} (have {case_slugs()})")
        if opts["record"] and not opts["live"]:
            raise CommandError("--record saves what the live AI said: add --live.")
        failed = 0
        for slug in slugs:
            case = load_case(slug)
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
            if result.problems:
                failed += 1
                self.stdout.write(self.style.ERROR(result.summary()))
            else:
                self.stdout.write(self.style.SUCCESS(result.summary()))
            if opts["record"] and result.recorded.get("proposal"):
                path = CASES_DIR / slug / "proposal.json"
                text = json.dumps(result.recorded["proposal"], indent=1, ensure_ascii=False)
                path.write_text(text + "\n", encoding="utf-8")
                self.stdout.write(f"  saved the AI's design to {path}")
        self.stdout.write(f"{len(slugs) - failed} of {len(slugs)} cases passed.")
        if failed:
            raise CommandError(f"{failed} case(s) differ from the expected answers.")
