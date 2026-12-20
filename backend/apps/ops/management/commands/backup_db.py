"""Back up the database now (it also runs nightly): ``python manage.py backup_db``."""

from django.core.management.base import BaseCommand, CommandError

from apps.ops.backups import BackupError, make_backup


class Command(BaseCommand):
    help = "Dump the database with pg_dump and store it in the backups storage."

    def handle(self, *args, **options):
        try:
            backup = make_backup()
        except BackupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Saved {backup.name} ({backup.size:,} bytes)."))
        for table, count in backup.counts.items():
            self.stdout.write(f"  {table}: {count:,} rows")
        if backup.removed:
            self.stdout.write(f"Removed {len(backup.removed)} old backup(s).")
