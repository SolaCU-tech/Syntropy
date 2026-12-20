from django.apps import AppConfig


class GoldenConfig(AppConfig):
    """Golden workbooks: whole-pipeline tests against answers worked out from the files."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.golden"
    label = "golden"
