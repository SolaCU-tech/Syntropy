from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    """Transactional email (Phase 3.5): one sending interface, templates, delivery logs."""

    name = "apps.notifications"
    label = "notifications"

    def ready(self) -> None:
        from . import webhooks  # noqa: F401  (connects the bounce/complaint handler)
