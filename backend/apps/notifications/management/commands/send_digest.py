"""Send last week's digest now, for checking it in Mailpit (Phase 7 exit gate).

    python manage.py send_digest "Ade's Provisions"
    python manage.py send_digest "Ade's Provisions" --today 2026-12-21

It goes to the owners and admins who haven't turned it off, even if this week's was sent.
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from apps.notifications.digest import build, send_digest
from apps.tenancy.models import Workspace


class Command(BaseCommand):
    help = "Send last week's digest email for one workspace now."

    def add_arguments(self, parser):
        parser.add_argument("workspace", help="The workspace's name or ID.")
        parser.add_argument("--today", help="Pretend today is this date (YYYY-MM-DD).")

    def handle(self, *args, workspace: str, today: str | None, **options):
        found = Workspace.objects.filter(name__iexact=workspace).exclude(status="archived")
        if not found.exists():
            try:
                found = Workspace.objects.filter(pk=workspace)
            except (ValueError, Exception):  # noqa: BLE001 - not a UUID
                found = Workspace.objects.none()
        if found.count() != 1:
            raise CommandError(f"No single workspace called '{workspace}'.")
        ws = found.get()
        day = date.fromisoformat(today) if today else None
        if build(ws, day) is None:
            self.stdout.write("Nothing to report for last week, so no digest was sent.")
            return
        sent = send_digest(ws, day, force=True)
        self.stdout.write(f"Sent the digest for {ws.name} to {sent} people.")
