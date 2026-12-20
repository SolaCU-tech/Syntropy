"""Prove the newest backup restores: ``python manage.py restore_check [--backup NAME]``.

Restores into a scratch database on the same server, compares row counts with those saved
at backup time, then drops the scratch database. Your live data is not touched.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.ops.backups import BackupError, restore_check


class Command(BaseCommand):
    help = "Restore the newest backup into a scratch database and check its row counts."

    def add_arguments(self, parser):
        parser.add_argument(
            "--backup", help="A backup name, e.g. backups/syntropy-20261209-003000.dump"
        )

    def handle(self, *args, **options):
        try:
            check = restore_check(options["backup"])
        except BackupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"Restored {check.name} into a scratch database.")
        for table, count in check.expected.items():
            got = check.restored.get(table)
            mark = "ok" if got == count else "DIFFERENT"
            shown = "missing" if got is None else f"{got:,}"
            self.stdout.write(f"  {table}: {count:,} at backup, {shown} restored  {mark}")
        if not check.passed:
            raise CommandError("The restore check failed: the restored row counts don't match.")
        self.stdout.write(self.style.SUCCESS("Restore check passed."))
