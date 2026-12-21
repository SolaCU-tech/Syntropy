"""Read test ledger photos with the live AI and score them (Phase 7 exit gate).

    python manage.py run_ledger_eval C:\\path\\to\\ledger-photos --save

See apps/ledgers/evaluation.py for the folder's layout. Gate: at least 95% of cells right,
and no wrong cell left unflagged. Uses your Gemini key: test with pages you wrote yourself,
not real customers' ledgers, while the key is on the free tier.
"""

import json
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.ledgers import evaluation, images
from apps.ledgers.reading import ask_reading, build


class Command(BaseCommand):
    help = "Score ledger photo reading against pages with known answers."

    def add_arguments(self, parser):
        parser.add_argument("folder")
        parser.add_argument("--save", action="store_true", help="Write docs/eval/ledgers-DATE.json")

    def handle(self, *args, folder: str, save: bool, **options):
        root = Path(folder)
        found = evaluation.pages(root) if root.is_dir() else []
        if not found:
            raise CommandError(f"No photo with a matching .csv in {root}.")
        total = evaluation.Score()
        report = []
        for photo_path, answer_path in found:
            expected = evaluation.load_expected(answer_path)
            photo = images.prepare(photo_path.read_bytes())
            year = date.today().year
            first = ask_reading(photo.data, None, workspace=None, table_id=None, year=year)
            second = None
            if settings.LEDGER_SECOND_READING:
                second = ask_reading(
                    photo.data,
                    None,
                    workspace=None,
                    table_id=None,
                    year=year,
                    columns=expected.headings,
                    purpose="ledger_check",
                )
            reading = build(first, second, None, None, kinds=expected.kinds)
            s = evaluation.score_page(photo_path.name, expected, reading)
            total.add(s)
            report.append(
                {
                    "page": photo_path.name,
                    "cells": s.cells,
                    "right": s.right,
                    "caught": s.caught,
                    "missed": s.missed,
                    "false_flags": s.false_flags,
                }
            )
            self.stdout.write(
                f"{photo_path.name}: {s.right}/{s.cells} right, {s.caught} caught, "
                f"{s.missed} missed, {s.false_flags} flagged but right"
            )
        passed = total.accuracy >= 0.95 and total.missed == 0
        self.stdout.write(
            f"\nAll pages: {total.accuracy:.1%} right ({total.right}/{total.cells}), "
            f"{total.caught} wrong but flagged, {total.missed} wrong and not flagged, "
            f"{total.false_flags} flagged but right. Gate {'PASSED' if passed else 'NOT passed'}."
        )
        for d in total.details:
            if not d["caught"]:
                self.stdout.write(f"  missed: {d}")
        if save:
            out = Path(settings.BASE_DIR).parent / "docs" / "eval" / f"ledgers-{date.today()}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                json.dumps(
                    {
                        "pages": report,
                        "accuracy": round(total.accuracy, 4),
                        "missed": total.missed,
                        "caught": total.caught,
                        "false_flags": total.false_flags,
                        "passed": passed,
                        "model": settings.AI_PROPOSAL_MODEL,
                        "check_model": settings.AI_QA_MODEL,
                        "details": total.details,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            self.stdout.write(f"Saved {out}")
