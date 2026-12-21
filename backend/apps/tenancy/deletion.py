"""Deleting a business (docs/data-governance.md, "Deleting").

An owner deletes a workspace in Settings. It is archived at once, so nobody can open it, and
any owner can restore it for ``WORKSPACE_PURGE_DAYS`` days (30 by default). After that the
nightly clean-up purges it: records, links, structure versions, uploads, reports, Activity and
everything else that belongs to it. Backups that still hold it age out on their own schedule.
"""

import logging
from datetime import timedelta

from django.apps import apps
from django.conf import settings
from django.db import connection, models, transaction
from django.utils import timezone

from .models import Membership, Role, Workspace

logger = logging.getLogger(__name__)


def purge_days() -> int:
    return getattr(settings, "WORKSPACE_PURGE_DAYS", 30)


def purge_after(workspace: Workspace):
    """When a deleted workspace is purged, or None if it isn't deleted."""
    if workspace.deleted_at is None:
        return None
    return workspace.deleted_at + timedelta(days=purge_days())


@transaction.atomic
def delete_workspace(workspace: Workspace, user) -> Workspace:
    """Archive the workspace now; the nightly clean-up purges it later."""
    from apps.audit.log import record

    workspace = Workspace.objects.select_for_update().get(pk=workspace.pk)
    workspace.deleted_from_status = workspace.status
    workspace.status = Workspace.Status.ARCHIVED
    workspace.deleted_at = timezone.now()
    workspace.save(update_fields=["status", "deleted_at", "deleted_from_status"])
    record(workspace, "workspace_deleted", f"Deleted {workspace.name}", actor=user)
    return workspace


def deleted_for(user):
    """Deleted workspaces this user owns and can still restore."""
    cutoff = timezone.now() - timedelta(days=purge_days())
    return Workspace.objects.filter(
        status=Workspace.Status.ARCHIVED,
        deleted_at__gt=cutoff,
        memberships__user=user,
        memberships__role=Role.OWNER,
    ).order_by("-deleted_at")


@transaction.atomic
def restore_workspace(workspace: Workspace, user) -> Workspace:
    from apps.audit.log import record

    workspace = Workspace.objects.select_for_update().get(pk=workspace.pk)
    workspace.status = workspace.deleted_from_status or Workspace.Status.ACTIVE
    workspace.deleted_at = None
    workspace.deleted_from_status = ""
    workspace.save(update_fields=["status", "deleted_at", "deleted_from_status"])
    record(workspace, "workspace_restored", f"Restored {workspace.name}", actor=user)
    return workspace


def _workspace_models() -> list[type[models.Model]]:
    """Every model with a foreign key to Workspace, other than memberships (kept to last)."""
    found = []
    for model in apps.get_models():
        for field in model._meta.get_fields():
            if (
                isinstance(field, models.ForeignKey)
                and field.related_model is Workspace
                and model is not Membership
            ):
                found.append(model)
                break
    return found


def _version_models() -> list[tuple[type[models.Model], str]]:
    """Models with a foreign key to SchemaVersion, and that key's name."""
    from apps.schema_registry.models import SchemaVersion

    return [
        (model, field.name)
        for model in apps.get_models()
        if model is not SchemaVersion
        for field in model._meta.get_fields()
        if isinstance(field, models.ForeignKey) and field.related_model is SchemaVersion
    ]


def purge_workspace(workspace: Workspace) -> dict[str, int]:
    """Remove the workspace and everything that belongs to it, for good."""
    from apps.ingestion.models import SourceFile
    from apps.ingestion.uploads import upload_storage
    from apps.schema_registry.models import SchemaVersion
    from apps.storage.models import BusinessRecord, RecordRelationship

    removed: dict[str, int] = {}
    workspace_id = str(workspace.pk)
    keys = [
        k
        for k in SourceFile.objects.filter(workspace=workspace).values_list(
            "storage_key", flat=True
        )
        if k
    ]
    with transaction.atomic():
        with connection.cursor() as cursor:
            # Lets the schema-version guard (schema_registry migration 0003) delete this
            # workspace's published versions, for this transaction only.
            cursor.execute(
                "SELECT set_config('syntropy.purging_workspace', %s, true)", [workspace_id]
            )
        # Links first: the database refuses to delete a record something links to.
        removed["links"] = RecordRelationship.objects.filter(workspace=workspace)._raw_delete(
            connection.alias
        )
        others = [m for m in _workspace_models() if m not in (BusinessRecord, SchemaVersion)]
        # Everything except records and structure versions, which other rows point at.
        for model in others:
            count = model.objects.filter(workspace=workspace).delete()[0]
            if count:
                removed[model._meta.label] = count
        removed["records"] = BusinessRecord.objects.filter(workspace=workspace).delete()[0]
        # Rows kept per structure version (such as compiled field rules).
        for model, name in _version_models():
            model.objects.filter(**{f"{name}__workspace": workspace}).delete()
        # Versions point at each other (based_on), so one raw statement removes them all.
        versions = SchemaVersion.objects.filter(workspace=workspace)
        removed["structure_versions"] = versions._raw_delete(connection.alias)
        organization = workspace.organization
        workspace.delete()
        if not organization.workspaces.exists():
            organization.delete()
        storage = upload_storage()
        transaction.on_commit(lambda: [storage.delete(key) for key in keys])
    removed["uploads"] = len(keys)
    logger.info("Workspace purged", extra={"workspace_id": workspace_id, "removed": removed})
    return removed


def purge_expired() -> int:
    """Nightly: purge workspaces deleted more than ``WORKSPACE_PURGE_DAYS`` days ago."""
    cutoff = timezone.now() - timedelta(days=purge_days())
    due = Workspace.objects.filter(status=Workspace.Status.ARCHIVED, deleted_at__lte=cutoff)
    count = 0
    for workspace in due:
        try:
            purge_workspace(workspace)
            count += 1
        except Exception:
            # One stuck workspace mustn't stop the rest; it is retried the next night.
            logger.exception("Workspace purge failed", extra={"workspace_id": str(workspace.pk)})
    return count
