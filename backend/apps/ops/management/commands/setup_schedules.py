from django.core.management.base import BaseCommand

from apps.ops.schedules import ensure_schedules


class Command(BaseCommand):
    help = "Create the standard scheduled jobs that are missing (existing ones are left alone)."

    def handle(self, *args, **options):
        created = ensure_schedules()
        for name in created:
            self.stdout.write(f"Created: {name}")
        if not created:
            self.stdout.write("All standard schedules already exist.")
