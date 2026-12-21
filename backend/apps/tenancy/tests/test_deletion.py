"""Deleting a business: archived at once, restorable for 30 days, then purged for good."""

from datetime import timedelta

import pytest
from django.apps import apps
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import IntegrityError, models, transaction
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.ingestion.models import SourceFile
from apps.ingestion.uploads import upload_storage
from apps.schema_registry import registry
from apps.schema_registry.management.commands.seed_retail_example import WORKSPACE_NAME
from apps.schema_registry.models import SchemaVersion
from apps.storage.models import BusinessRecord, RecordRelationship
from apps.tenancy.deletion import purge_expired, purge_workspace
from apps.tenancy.models import Organization, Role, Workspace
from apps.tenancy.services import create_workspace

pytestmark = pytest.mark.django_db


def delete_url(workspace) -> str:
    return reverse("workspace-delete", kwargs={"workspace_id": workspace.id})


def restore_url(workspace) -> str:
    return reverse("workspace-restore", kwargs={"workspace_id": workspace.id})


def test_owner_deletes_by_typing_the_name(client_for, workspace, owner):
    client = client_for(owner)
    wrong = client.post(delete_url(workspace), {"confirm_name": "Ade"}, format="json")
    assert wrong.status_code == 400
    assert "confirm_name" in wrong.json()["details"]

    response = client.post(
        delete_url(workspace), {"confirm_name": "  ade's   PROVISIONS "}, format="json"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Ade's Provisions"
    workspace.refresh_from_db()
    assert workspace.status == Workspace.Status.ARCHIVED
    assert workspace.deleted_from_status == Workspace.Status.SETUP
    # Gone from the list and every workspace endpoint at once.
    assert client.get(reverse("workspace-list")).json() == []
    assert (
        client.get(reverse("workspace-detail", kwargs={"workspace_id": workspace.id})).status_code
        == 404
    )
    assert AuditEvent.objects.filter(workspace=workspace, kind="workspace_deleted").exists()


@pytest.mark.parametrize("role", [Role.ADMIN, Role.EDITOR, Role.VIEWER])
def test_only_the_owner_can_delete(client_for, workspace, add_member, role):
    user = add_member(role)
    response = client_for(user).post(
        delete_url(workspace), {"confirm_name": workspace.name}, format="json"
    )
    assert response.status_code == 403
    workspace.refresh_from_db()
    assert workspace.status != Workspace.Status.ARCHIVED


def test_owner_restores_within_the_window(client_for, workspace, owner, add_member):
    editor = add_member(Role.EDITOR)
    Workspace.objects.filter(pk=workspace.pk).update(status=Workspace.Status.ACTIVE)
    client = client_for(owner)
    client.post(delete_url(workspace), {"confirm_name": workspace.name}, format="json")

    # Editors can't see or restore it.
    assert client_for(editor).get(reverse("workspace-deleted")).json() == []
    assert client_for(editor).post(restore_url(workspace)).status_code == 404

    listed = client.get(reverse("workspace-deleted")).json()
    assert [w["name"] for w in listed] == [workspace.name]
    response = client.post(restore_url(workspace))
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    workspace.refresh_from_db()
    assert workspace.deleted_at is None
    assert client.get(reverse("workspace-deleted")).json() == []
    assert len(client_for(editor).get(reverse("workspace-list")).json()) == 1


def test_a_workspace_archived_without_deleting_is_not_restorable(client_for, workspace, owner):
    Workspace.objects.filter(pk=workspace.pk).update(status=Workspace.Status.ARCHIVED)
    assert client_for(owner).get(reverse("workspace-deleted")).json() == []
    assert client_for(owner).post(restore_url(workspace)).status_code == 404


def test_published_versions_still_cannot_be_deleted_outside_a_purge(workspace, owner, retail):
    version = registry.publish(registry.create_draft(workspace, retail, created_by=owner))
    with pytest.raises(IntegrityError), transaction.atomic():
        SchemaVersion.objects.filter(pk=version.pk)._raw_delete("default")


def _rows_for(workspace_id) -> dict[str, int]:
    left = {}
    for model in apps.get_models():
        for field in model._meta.get_fields():
            if isinstance(field, models.ForeignKey) and field.related_model is Workspace:
                count = model.objects.filter(**{f"{field.name}_id": workspace_id}).count()
                if count:
                    left[model._meta.label] = count
    return left


def test_purge_removes_everything_and_leaves_other_businesses_alone(
    settings, owner, retail, django_capture_on_commit_callbacks
):
    from apps.insights.services import refresh
    from apps.ops.tasks import suggest_workspace

    settings.DEBUG = True
    call_command("seed_demo")
    demo = Workspace.objects.get(name=WORKSPACE_NAME)
    # A second structure version, so the purge meets the based_on chain.
    doc = registry.to_document(registry.get_active_version(demo))
    registry.publish(registry.create_draft(demo, doc, created_by=None))
    refresh(demo)
    suggest_workspace.run(str(demo.id))
    key = upload_storage().save("uploads/demo.csv", ContentFile(b"a,b\n1,2\n"))
    SourceFile.objects.create(
        workspace=demo, name="demo.csv", kind="csv", storage_key=key, size=8, sha256="0" * 64
    )

    other = create_workspace(owner, "Other shop")
    registry.publish(registry.create_draft(other, retail, created_by=owner))
    before_other = _rows_for(other.id)

    assert RecordRelationship.objects.filter(workspace=demo).exists()
    assert _rows_for(demo.id)
    demo_id, org_id = demo.id, demo.organization_id
    demo.status = Workspace.Status.ARCHIVED
    demo.deleted_at = timezone.now() - timedelta(days=31)
    demo.save()

    with django_capture_on_commit_callbacks(execute=True):
        assert purge_expired() == 1
    assert not Workspace.objects.filter(pk=demo_id).exists()
    assert _rows_for(demo_id) == {}
    assert not SchemaVersion.objects.filter(workspace_id=demo_id).exists()
    assert not Organization.objects.filter(pk=org_id).exists()
    assert not upload_storage().exists(key)
    assert _rows_for(other.id) == before_other
    assert BusinessRecord.objects.filter(workspace=other).count() == 0


def test_recently_deleted_workspaces_are_not_purged(workspace, owner):
    Workspace.objects.filter(pk=workspace.pk).update(
        status=Workspace.Status.ARCHIVED, deleted_at=timezone.now() - timedelta(days=29)
    )
    assert purge_expired() == 0
    assert Workspace.objects.filter(pk=workspace.pk).exists()


def test_purge_keeps_an_organization_that_has_other_workspaces(owner):
    first = create_workspace(owner, "First")
    second = Workspace.objects.create(organization=first.organization, name="Second", slug="second")
    purge_workspace(first)
    assert Workspace.objects.filter(pk=second.pk).exists()
