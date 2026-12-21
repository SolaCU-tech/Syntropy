"""The audit log behind Activity (spec sections 18 and 20): who did what, and when.

Events are written in the same transaction as the change they describe, so a change that
rolls back leaves no event behind. They are never edited.
"""

import uuid

from django.conf import settings
from django.db import models

from apps.tenancy.models import Workspace


class AuditEvent(models.Model):
    class Kind(models.TextChoices):
        RECORD_CREATED = "record_created", "Record added"
        RECORD_UPDATED = "record_updated", "Record edited"
        RECORD_DELETED = "record_deleted", "Record deleted"
        IMPORT = "import", "Import"
        ACTIVATED = "activated", "Workspace activated"
        SCHEMA_PUBLISHED = "schema_published", "Structure published"
        SYNC_CONFLICT = "sync_conflict", "Sync conflict"
        MEMBER_INVITED = "member_invited", "Member invited"
        MEMBER_JOINED = "member_joined", "Member joined"
        MEMBER_CHANGED = "member_changed", "Member's access changed"
        MEMBER_REMOVED = "member_removed", "Member removed"
        INVITE_REVOKED = "invite_revoked", "Invitation cancelled"
        REPORT_SAVED = "report_saved", "Report saved"
        REPORT_DELETED = "report_deleted", "Report deleted"
        SETTINGS_CHANGED = "settings_changed", "Settings changed"
        EXPORTED = "exported", "Data exported"
        CHANGE_APPLIED = "change_applied", "Change approved"
        CHANGE_FAILED = "change_failed", "Change failed"
        CHANGE_DECLINED = "change_declined", "Suggestion declined"
        CHANGE_UNDONE = "change_undone", "Change undone"
        WORKSPACE_DELETED = "workspace_deleted", "Business deleted"
        WORKSPACE_RESTORED = "workspace_restored", "Business restored"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="audit_events")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    kind = models.CharField(max_length=24, choices=Kind.choices)
    summary = models.CharField(max_length=300)
    table_id = models.CharField(max_length=60, blank=True)
    record_id = models.UUIDField(null=True, blank=True)
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "audit_events"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["workspace", "-created_at"], name="audit_ws_time"),
            models.Index(fields=["workspace", "record_id"], name="audit_ws_record"),
        ]

    def __str__(self) -> str:
        return f"{self.kind}: {self.summary}"
