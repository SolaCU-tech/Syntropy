"""Change proposals: a change to a workspace that waits for the owner's approval.

Spec sections 8 (versioning) and 19 (Suggestions), FR-15 to FR-17. A proposal holds typed
operations (``operations.py``), the structure version it was built on, and the impact
preview the owner sees before approving. Approving applies every operation in one
transaction and publishes a new structure version; an applied change can be undone while
nothing has come to depend on it.
"""

import uuid

from django.conf import settings
from django.db import models

from apps.schema_registry.models import SchemaVersion
from apps.tenancy.models import Workspace


class ChangeProposal(models.Model):
    class Kind(models.TextChoices):
        STRUCTURE = "structure", "Structure change"
        DATA_FIX = "data_fix", "Data fix"
        REPORT = "report", "Report idea"

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for approval"
        LATER = "later", "Set aside for later"
        DECLINED = "declined", "Declined"
        APPLYING = "applying", "Being applied"
        APPLIED = "applied", "Applied"
        FAILED = "failed", "Failed"
        UNDONE = "undone", "Undone"

    class Risk(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    OPEN = (Status.PENDING, Status.LATER)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="change_proposals"
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    # What made it: "detector:<name>", "ai", or "manual".
    source = models.CharField(max_length=60, default="manual")
    title = models.CharField(max_length=160)
    explanation = models.TextField(blank=True)
    # Plain sentences with the facts behind it ("42 sales notes mention a delivery fee").
    evidence = models.JSONField(default=list, blank=True)
    risk = models.CharField(max_length=8, choices=Risk.choices, default=Risk.LOW)
    # The typed operations, with the IDs the new tables, fields and links will get.
    operations = models.JSONField(default=list)
    # What changes, worked out against ``base_version`` (impact.py).
    impact = models.JSONField(default=dict, blank=True)
    base_version = models.ForeignKey(
        SchemaVersion, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    applied_version = models.ForeignKey(
        SchemaVersion, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    # The same suggestion isn't made twice while one is open or was declined.
    dedupe_key = models.CharField(max_length=200, blank=True)
    later_until = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    # What undo needs: the values a data fix replaced, the records a change filled in.
    undo = models.JSONField(default=dict, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "change_proposals"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["workspace", "status"], name="change_ws_status")]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "dedupe_key"],
                condition=~models.Q(dedupe_key="") & models.Q(status__in=["pending", "later"]),
                name="change_one_open_per_key",
            )
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.status})"


class AskedQuestion(models.Model):
    """An Ask question that was answered, kept so questions asked again and again can be
    suggested as saved reports (spec section 19, report ideas). Kept 90 days."""

    id = models.BigAutoField(primary_key=True)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="+")
    question = models.CharField(max_length=300)
    title = models.CharField(max_length=120, blank=True)
    chart = models.CharField(max_length=10, blank=True)
    query = models.JSONField()
    # The query without its date range, so "this month" and "last month" count as one.
    query_hash = models.CharField(max_length=64)
    asked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "asked_questions"
        indexes = [
            models.Index(fields=["workspace", "query_hash"], name="asked_ws_hash"),
            models.Index(fields=["created_at"], name="asked_created"),
        ]

    def __str__(self) -> str:
        return self.question
