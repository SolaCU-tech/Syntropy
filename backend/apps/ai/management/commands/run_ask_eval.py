"""Score Ask against its evaluation set (spec section 21: 30 to 50 questions).

    python manage.py run_ask_eval                   # the real model (AI_PROVIDER)
    python manage.py run_ask_eval --provider gold   # the gold answers: checks our own code
    python manage.py run_ask_eval --question 4      # one question
    python manage.py run_ask_eval --save            # also write docs/eval/ask-<date>-<provider>.md

The shop is synthetic and is loaded in a transaction that is rolled back, so nothing is
left in the database. Only the structure goes to the model.
"""

from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.ai.evaluation.ask_eval import QUESTIONS, markdown_report, run_ask_eval


class Command(BaseCommand):
    help = "Run the Ask evaluation set and print scores."

    def add_arguments(self, parser):
        parser.add_argument(
            "--provider", default=None, help="'gold' or the configured AI_PROVIDER."
        )
        parser.add_argument("--question", type=int, action="append", help="Only this question.")
        parser.add_argument("--save", action="store_true", help="Write a report to docs/eval/.")
        parser.add_argument("--min-score", type=float, default=None)

    def handle(self, *args, **options):
        provider = options["provider"] or settings.AI_PROVIDER
        key_setting = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}.get(provider)
        if key_setting and not getattr(settings, key_setting):
            raise CommandError(
                f"{key_setting} isn't set. Add it to backend/.env, or run with --provider gold."
            )
        if provider not in ("gold", settings.AI_PROVIDER):
            raise CommandError(
                f"--provider must be 'gold' or the configured AI_PROVIDER ({settings.AI_PROVIDER})."
            )
        model = "gold answers" if provider == "gold" else settings.AI_ASK_MODEL
        count = len(options["question"] or QUESTIONS)
        self.stdout.write(f"Asking {count} question(s) with {provider} ({model})...\n")
        run = run_ask_eval(
            provider,
            options["question"],
            progress=lambda i, r: self.stdout.write(
                f"  {i:>2}. {'ok ' if r.passed else 'NO '} {r.question} ({r.seconds:.1f}s)"
            ),
        )
        report = markdown_report(run, provider=provider, model=model)
        self.stdout.write("\n" + report)
        if options["save"]:
            out_dir = Path(settings.BASE_DIR).parent / "docs" / "eval"
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"ask-{date.today().isoformat()}-{provider}.md"
            path.write_text(report + "\n", encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"\nSaved {path}"))
        if options["min_score"] is not None and run.score < options["min_score"]:
            raise CommandError(f"Score {run.score:.2f} is below {options['min_score']:.2f}.")
