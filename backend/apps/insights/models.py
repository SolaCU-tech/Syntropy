"""Insight cards (spec sections 10 and 19, FR-21).

A detector computes a finding with plain SQL through the query engine; its numbers, the
query AST that produced them and a link to the records behind them are stored here. An LLM
may only rephrase the sentence (ADR-23). Owners can dismiss or snooze a card.
"""

import uuid

from django.conf import settings
from django.db import models

from apps.tenancy.models import Workspace


class Insight(models.Model):
    class Kind(models.TextChoices):
        PERIOD_CHANGE = "period_change", "Change on last period"
        TOP_MOVER = "top_mover", "Top mover"
        DEBTORS = "debtors", "Who owes you"
        LOW_STOCK = "low_stock", "Low stock"
        CONCENTRATION = "concentration", "Sales concentration"
        UNUSUAL_DAY = "unusual_day", "Unusual day"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="insights")
    # Identifies the finding across refreshes, so a dismissal sticks while it still holds.
    key = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    score = models.PositiveSmallIntegerField(default=50)
    title = models.CharField(max_length=120)
    # The sentence with {placeholders}, the values that fill them, and the result.
    template = models.TextField()
    values = models.JSONField(default=dict)
    sentence = models.TextField()
    phrased = models.BooleanField(default=False)
    # {"name": {"value": "45000.00", "type": "money", "currency": "NGN", "text": "₦45,000"}}
    numbers = models.JSONField(default=dict)
    headline = models.CharField(max_length=40, blank=True)
    query = models.JSONField()
    link = models.JSONField(null=True, blank=True)
    chart = models.JSONField(null=True, blank=True)
    why = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    dismissed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    snoozed_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "insights"
        ordering = ["-score", "-updated_at"]
        constraints = [
            models.UniqueConstraint(fields=["workspace", "key"], name="insight_key_unique"),
        ]

    def __str__(self) -> str:
        return self.title


class AnomalyReview(models.Model):
    """The AI's judgement of one unusual day (apps/insights/anomalies.py), kept so the same
    day isn't sent again each night. Asked again when the day's numbers change."""

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=200)
    fingerprint = models.CharField(max_length=16)
    show = models.BooleanField()
    # The sentence with {placeholders}; blank when the AI's sentence failed the check.
    sentence = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "anomaly_reviews"
        constraints = [
            models.UniqueConstraint(fields=["workspace", "key"], name="anomaly_review_key_unique"),
        ]

    def __str__(self) -> str:
        return self.key
