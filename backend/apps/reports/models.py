"""Saved reports (spec sections 10 and 19, FR-12 and FR-13).

A report is a saved query AST plus how to show it: a chart, the date field its date range
applies to, and a default period. Running one is ordinary SQL with no AI call. Starter
reports are made from the structure when a workspace is activated.
"""

import uuid

from django.conf import settings
from django.db import models

from apps.tenancy.models import Workspace


class Report(models.Model):
    class Chart(models.TextChoices):
        AUTO = "auto", "Chosen from the data"
        LINE = "line", "Line"
        BAR = "bar", "Bars"
        NUMBER = "number", "Numbers"
        TABLE = "table", "Table"
        PIVOT = "pivot", "Cross-table"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="reports")
    title = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True)
    # The query AST (apps/query/spec.py), by SSD field ID.
    query = models.JSONField()
    # {"field": "fld_x", "via": [...]}: the date the report's date range applies to.
    date_field = models.JSONField(null=True, blank=True)
    default_period = models.CharField(max_length=20, default="all")
    chart = models.CharField(max_length=10, choices=Chart.choices, default=Chart.AUTO)
    # Set for reports made from the structure ("sales_summary", "who_owes_you", ...).
    starter_key = models.CharField(max_length=40, blank=True)
    pinned = models.BooleanField(default=False, help_text="Shown on Home.")
    # The schema version the query was last checked against.
    schema_version = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "starter_key"],
                condition=~models.Q(starter_key=""),
                name="report_one_starter_each",
            )
        ]

    def __str__(self) -> str:
        return self.title


class Dashboard(models.Model):
    """A custom dashboard (FR-24, spec section 10): saved reports pinned on a grid, with one
    date range for all of them. Home stays the default dashboard."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="dashboards")
    title = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True)
    # The date range every dated report on it uses ("this_month", ... or "all").
    period = models.CharField(max_length=20, default="this_month")
    # [{"report": "<report ID>", "x": 0, "y": 0, "w": 6, "h": 4}] on a 12-column grid.
    tiles = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dashboards"
        ordering = ["created_at"]

    def __str__(self) -> str:
        return self.title


class ReportSchedule(models.Model):
    """One member's standing request to get a report by email (Phase 7): every morning for
    yesterday, every Monday for last week, or on the 1st for last month. Owners and admins
    only, like exports, since the email carries the report's rows."""

    class Frequency(models.TextChoices):
        DAILY = "daily", "Every morning, for yesterday"
        WEEKLY = "weekly", "Every Monday, for last week"
        MONTHLY = "monthly", "On the 1st, for last month"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="schedules")
    membership = models.ForeignKey(
        "tenancy.Membership", on_delete=models.CASCADE, related_name="report_schedules"
    )
    frequency = models.CharField(max_length=10, choices=Frequency.choices)
    # The start of the last period sent, so a period is never sent twice.
    last_sent_for = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "report_schedules"
        constraints = [
            models.UniqueConstraint(fields=["report", "membership"], name="one_schedule_each")
        ]

    def __str__(self) -> str:
        return f"{self.report} ({self.frequency})"
