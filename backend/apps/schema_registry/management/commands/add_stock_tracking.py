"""Give existing workspaces a worked-out "In stock" field (ADR-29).

    python manage.py add_stock_tracking            # every workspace with a published structure
    python manage.py add_stock_tracking <id> ...   # only these workspaces

Safe to run more than once: a workspace that already has it is left alone.
"""

from django.core.management.base import BaseCommand

from apps.schema_registry.stock import track_stock
from apps.tenancy.models import Workspace


class Command(BaseCommand):
    help = 'Add a worked-out "In stock" field to workspaces whose structure supports one.'

    def add_arguments(self, parser):
        parser.add_argument("workspace_ids", nargs="*", help="Workspace IDs (default: all)")

    def handle(self, *args, workspace_ids: list[str], **options):
        workspaces = Workspace.objects.all()
        if workspace_ids:
            workspaces = workspaces.filter(id__in=workspace_ids)
        changed = 0
        for workspace in workspaces.order_by("created_at"):
            for item in track_stock(workspace):
                changed += 1
                self.stdout.write(f"{workspace.name}: {item['message']}")
        self.stdout.write(self.style.SUCCESS(f"Done: {changed} field(s) added."))
