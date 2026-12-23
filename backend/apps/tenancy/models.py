"""Organizations, workspaces and memberships (FR-01).

An organization owns workspaces (and, later, billing). A workspace is one business's
isolated space. A membership gives one user one role in one workspace; it is the only thing
that grants access to a workspace's data (spec section 6).
"""

import uuid

from django.conf import settings
from django.db import models


class Organization(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class StorageBackend(models.TextChoices):
    # ADR-08 (Provisional): JSONB records in shared tables. The registry keeps this per
    # workspace so a workspace can later move to its own schema or database (ADR-09).
    SHARED_JSONB = "shared_jsonb", "Shared JSONB tables"


class Workspace(models.Model):
    class Status(models.TextChoices):
        SETUP = "setup", "Being set up"
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    # UUIDs, so workspace IDs in URLs can't be guessed or counted.
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="workspaces"
    )
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=60)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SETUP)
    timezone = models.CharField(max_length=64, default="Africa/Lagos")
    currency = models.CharField(max_length=3, default="NGN")
    # How far, in percent, an editor may change a filled-in number (ADR-32). Owners and
    # admins have no limit.
    worked_out_change_limit = models.PositiveSmallIntegerField(default=10)
    storage_backend = models.CharField(
        max_length=32, choices=StorageBackend.choices, default=StorageBackend.SHARED_JSONB
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Set when an owner deletes the workspace: it is archived at once and purged
    # WORKSPACE_PURGE_DAYS later (apps/tenancy/deletion.py). Restoring puts the status back.
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_from_status = models.CharField(max_length=16, blank=True)

    class Meta:
        ordering = ["name", "created_at"]
        constraints = [
            # The slug is the workspace's web address (/w/<slug>/home), so no two share one,
            # not even a deleted one: it may be restored.
            models.UniqueConstraint(fields=["slug"], name="workspace_slug_unique"),
            models.CheckConstraint(
                condition=models.Q(status__in=["setup", "active", "archived"]),
                name="workspace_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Role(models.TextChoices):
    OWNER = "owner", "Owner"
    ADMIN = "admin", "Admin"
    EDITOR = "editor", "Editor"
    VIEWER = "viewer", "Viewer"


class Membership(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=16, choices=Role.choices)
    # Table access (spec section 5): null means every table; otherwise the table IDs an
    # editor or viewer may see. Owners and admins always see every table.
    table_access = models.JSONField(null=True, blank=True)
    # The Monday email with last week's numbers (apps/notifications/digest.py). Only owners
    # and admins get it; each can turn it off in Settings.
    weekly_digest = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "workspace"], name="membership_unique"),
            models.CheckConstraint(
                condition=models.Q(role__in=["owner", "admin", "editor", "viewer"]),
                name="membership_role_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} · {self.workspace} ({self.role})"

    @property
    def allowed_tables(self) -> frozenset[str] | None:
        if self.role in (Role.OWNER, Role.ADMIN) or self.table_access is None:
            return None
        return frozenset(self.table_access)


class Invitation(models.Model):
    """An emailed invitation to join a workspace (spec section 15, members and roles).

    Only a hash of the token is stored; the token itself is in the emailed link.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="invitations")
    email = models.EmailField()
    role = models.CharField(max_length=16, choices=Role.choices)
    table_access = models.JSONField(null=True, blank=True)
    token_hash = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.email} → {self.workspace} ({self.role})"
