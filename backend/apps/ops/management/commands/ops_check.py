"""Checks for the Phase 3.5 exit gate, run against a live setup.

python manage.py ops_check jobs                      # the scheduler and a worker are running
python manage.py ops_check email you@example.com     # send a verification email for real
python manage.py ops_check error --workspace <slug>  # send a deliberate error to Sentry
"""

import time
import uuid

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError

from apps.ops import monitoring
from apps.ops.context import bind_workspace
from apps.ops.tasks import HEARTBEAT_KEY
from apps.tenancy.models import Workspace


class DeliberateTestError(Exception):
    """Raised on purpose by ``ops_check error`` to prove error tracking works."""


class Command(BaseCommand):
    help = "Check scheduled jobs, real email sending and error tracking (Phase 3.5 exit gate)."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="check", required=True)
        jobs = sub.add_parser("jobs", help="Wait for the every-minute heartbeat job to run.")
        jobs.add_argument("--wait", type=int, default=90, help="Seconds to wait (default 90).")
        email = sub.add_parser("email", help="Send a verification email to an address.")
        email.add_argument("to")
        email.add_argument(
            "--queue",
            action="store_true",
            help="Send through the Celery queue (needs a worker) instead of right away.",
        )
        error = sub.add_parser("error", help="Send a deliberate error to Sentry.")
        error.add_argument("--workspace", required=True, help="Workspace slug or ID to tag.")

    def handle(self, *args, check, **options):
        getattr(self, f"check_{check}")(**options)

    def check_jobs(self, wait: int, **_):
        before = cache.get(HEARTBEAT_KEY)
        self.stdout.write(f"Waiting up to {wait}s for the heartbeat job (runs every minute)...")
        deadline = time.time() + wait
        while time.time() < deadline:
            beat = cache.get(HEARTBEAT_KEY)
            if beat is not None and beat != before:
                self.stdout.write(
                    self.style.SUCCESS(
                        "The scheduler queued the heartbeat and a worker ran it. "
                        "Its 'Heartbeat' log line is in the worker's output."
                    )
                )
                return
            time.sleep(2)
        raise CommandError(
            "No heartbeat. Is `celery -A config beat` running, and a worker "
            "(`celery -A config worker --pool=solo` on Windows)? Is REDIS_URL set in .env?"
        )

    def check_email(self, to: str, queue: bool, **_):
        from apps.notifications.email import render, send_rendered
        from apps.notifications.tasks import deliver_email

        rendered = render(
            "verify_email",
            {
                "first_name": "",
                "verify_url": f"{settings.FRONTEND_URL}/account/verify-email/ops-check-test",
                "expiry_days": settings.ACCOUNT_EMAIL_CONFIRMATION_EXPIRE_DAYS,
            },
        )
        provider = settings.EMAIL_PROVIDER
        if queue:
            log = send_rendered("verify_email", to, rendered)
            self.stdout.write(f"Queued email #{log.pk} via {provider}; a worker will send it.")
            return
        from apps.notifications.models import EmailLog

        log = EmailLog.objects.create(
            template="verify_email", to=to, subject=rendered.subject, provider=provider
        )
        deliver_email.apply(args=(log.pk, rendered.subject, rendered.text, rendered.html))
        log.refresh_from_db()
        if log.status != EmailLog.Status.SENT:
            raise CommandError(f"Sending failed: {log.error or log.status}")
        where = "Open http://localhost:8025" if provider == "smtp" else f"Check the inbox of {to}"
        extra = (
            f" (provider message ID {log.provider_message_id})" if log.provider_message_id else ""
        )
        self.stdout.write(self.style.SUCCESS(f"Sent via {provider}{extra}. {where}."))

    def check_error(self, workspace: str, **_):
        if not settings.SENTRY_DSN:
            raise CommandError("SENTRY_DSN isn't set in .env, so error tracking is off.")
        ws = Workspace.objects.filter(slug=workspace).first()
        if ws is None:
            try:
                ws = Workspace.objects.filter(pk=uuid.UUID(workspace)).first()
            except ValueError:
                ws = None
        if ws is None:
            raise CommandError(f"No workspace with slug or ID '{workspace}'.")
        bind_workspace(ws.id)
        try:
            raise DeliberateTestError("Deliberate test error from ops_check (Phase 3.5 exit gate)")
        except DeliberateTestError as exc:
            event_id = monitoring.capture_exception(exc)
        monitoring.flush()
        self.stdout.write(
            self.style.SUCCESS(
                f"Sent to Sentry as event {event_id}, tagged workspace_id={ws.id}. "
                "It shows under Issues as DeliberateTestError."
            )
        )
