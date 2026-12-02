from django.apps import AppConfig


class OpsConfig(AppConfig):
    """Operations (Phase 3.5): scheduled jobs, structured logs, error tracking, health and
    alerts."""

    name = "apps.ops"
    label = "ops"

    def ready(self) -> None:
        from django.db.models.signals import post_migrate

        from . import signals  # noqa: F401  (Celery signal handlers)
        from .schedules import ensure_schedules_after_migrate

        post_migrate.connect(ensure_schedules_after_migrate)
