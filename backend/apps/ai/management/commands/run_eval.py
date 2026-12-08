"""Score the AI pipeline against the evaluation set (Phase 4 exit gate: "Eval set scored").

    python manage.py run_eval                    # the real model (AI_PROVIDER: gemini or groq)
    python manage.py run_eval --provider gold    # the gold answers: checks our own code
    python manage.py run_eval --case 03          # one case
    python manage.py run_eval --save             # also write docs/eval/<date>-<provider>.md

The cases are synthetic, so running them on Gemini's free tier is fine; real customer data
needs a paid key.
"""

from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.ai.evaluation.runner import load_cases, markdown_report, run_eval, summary


class Command(BaseCommand):
    help = "Run the evaluation set and print scores."

    def add_arguments(self, parser):
        parser.add_argument(
            "--provider",
            default=None,
            help="'gold' for the gold answers, otherwise the configured AI_PROVIDER.",
        )
        parser.add_argument("--case", action="append", help="Run only cases starting with this.")
        parser.add_argument("--save", action="store_true", help="Write a report to docs/eval/.")
        parser.add_argument(
            "--min-score",
            type=float,
            default=None,
            help="Exit with an error if the overall score is below this (for CI).",
        )

    def handle(self, *args, **options):
        provider = options["provider"] or settings.AI_PROVIDER
        key_setting = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}.get(provider)
        if key_setting and not getattr(settings, key_setting):
            raise CommandError(
                f"{key_setting} isn't set. Add it to backend/.env ({key_setting}=your-key, "
                "no spaces), or run with --provider gold."
            )
        if provider not in ("gold", settings.AI_PROVIDER):
            raise CommandError(
                f"--provider must be 'gold' or the configured AI_PROVIDER ({settings.AI_PROVIDER})."
            )
        cases = load_cases(options["case"])
        if not cases:
            raise CommandError("No matching cases.")
        models = (
            "gold answers"
            if provider == "gold"
            else f"proposal {settings.AI_PROPOSAL_MODEL}, QA {settings.AI_QA_MODEL}"
        )
        self.stdout.write(f"Running {len(cases)} case(s) with {provider} ({models})...\n")
        results = run_eval(
            provider,
            options["case"],
            progress=lambda r: self.stdout.write(
                f"  {r.slug}: {r.status}, score {r.overall:.2f}, {r.seconds:.0f}s, "
                f"{r.calls} AI calls"
            ),
        )
        report = markdown_report(results, provider=provider, models=models)
        self.stdout.write(report)

        if options["save"]:
            out_dir = Path(settings.BASE_DIR).parent / "docs" / "eval"
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"{date.today().isoformat()}-{provider}.md"
            path.write_text(report + "\n", encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"\nSaved {path}"))

        overall = summary(results).get("overall", 0.0)
        if options["min_score"] is not None and overall < options["min_score"]:
            raise CommandError(f"Overall score {overall:.2f} is below {options['min_score']:.2f}.")
