"""The standard schedules, stored in the database by django-celery-beat.

``ensure_schedules`` creates any that are missing (it runs after every ``migrate``, and as
``manage.py setup_schedules``). It never overwrites a schedule someone changed in /admin, so
a paused or re-timed job stays the way it was left.
"""

import json
import logging

logger = logging.getLogger(__name__)

# Times are UTC. 01:00 UTC is 02:00 in Lagos.
STANDARD_SCHEDULES = [
    {
        "name": "Heartbeat (every minute)",
        "task": "syntropy.ops.heartbeat",
        "every_seconds": 60,
    },
    {
        "name": "Sync watch (every 15 minutes)",
        "task": "syntropy.sync.watch_batches",
        "every_seconds": 15 * 60,
    },
    {
        "name": "Nightly database backup",
        "task": "syntropy.ops.backup",
        "crontab": {"minute": "30", "hour": "0"},
    },
    {
        "name": "Nightly insight refresh",
        "task": "syntropy.insights.refresh_all",
        "crontab": {"minute": "0", "hour": "1"},
    },
    {
        "name": "Nightly suggestions",
        "task": "syntropy.changes.suggest_all",
        "crontab": {"minute": "15", "hour": "1"},
    },
    {
        # Hourly, because Monday morning comes at a different hour in each time zone.
        "name": "Weekly digest (hourly check)",
        "task": "syntropy.digest.send_due",
        "crontab": {"minute": "5", "hour": "*"},
    },
    {
        # Hourly too: a report emailed each morning, Monday or 1st, in local time.
        "name": "Report emails (hourly check)",
        "task": "syntropy.reports.send_due",
        "crontab": {"minute": "10", "hour": "*"},
    },
    {
        "name": "Nightly clean-up",
        "task": "syntropy.ops.cleanup",
        "crontab": {"minute": "30", "hour": "1"},
    },
]


def ensure_schedules() -> list[str]:
    from django_celery_beat.models import CrontabSchedule, IntervalSchedule, PeriodicTask

    created = []
    for spec in STANDARD_SCHEDULES:
        if PeriodicTask.objects.filter(name=spec["name"]).exists():
            continue
        fields: dict[str, object] = {}
        if "every_seconds" in spec:
            fields["interval"], _ = IntervalSchedule.objects.get_or_create(
                every=spec["every_seconds"], period=IntervalSchedule.SECONDS
            )
        else:
            fields["crontab"], _ = CrontabSchedule.objects.get_or_create(
                timezone="UTC",
                day_of_week="*",
                day_of_month="*",
                month_of_year="*",
                **spec["crontab"],
            )
        PeriodicTask.objects.create(
            name=spec["name"], task=spec["task"], kwargs=json.dumps({}), **fields
        )
        created.append(spec["name"])
    if created:
        logger.info("Created schedules", extra={"schedules": created})
    return created


def ensure_schedules_after_migrate(sender, using="default", **kwargs) -> None:
    # post_migrate fires once per app; act once, after django-celery-beat's tables exist.
    if getattr(sender, "label", None) == "django_celery_beat":
        ensure_schedules()
