"""Every workspace has a web address of its own, also when names repeat."""

from importlib import import_module

import pytest
from django.apps import apps
from django.db import IntegrityError, connection, transaction

from apps.notifications.models import Notification
from apps.tenancy import services
from apps.tenancy.deletion import delete_workspace, restore_workspace
from apps.tenancy.models import Workspace
from apps.tenancy.services import create_workspace

pytestmark = pytest.mark.django_db


def test_the_same_business_can_be_set_up_again_and_again(client_for, owner):
    client = client_for(owner)
    made = []
    for n in range(4):
        response = client.post(
            "/api/onboarding/",
            {"business_name": "OtessChips", "business_type": "restaurant", "size": "2_5"},
            format="json",
        )
        assert response.status_code == 201, response.data
        made.append(response.data["workspace"])
        if n < 2:
            delete_workspace(Workspace.objects.get(pk=made[-1]["id"]), owner)
    slugs = ["otesschips", "otesschips-2", "otesschips-3", "otesschips-4"]
    assert [w["slug"] for w in made] == slugs
    # A deleted one comes back at the address it had.
    restore_workspace(Workspace.objects.get(pk=made[0]["id"]), owner)
    listed = [(w["id"], w["slug"]) for w in client.get("/api/workspaces/").data]
    assert listed == [(made[n]["id"], slugs[n]) for n in (0, 2, 3)]


def test_names_with_no_letters_we_can_write_in_an_address(owner):
    assert [create_workspace(owner, name).slug for name in ("店", "!!!")] == [
        "workspace",
        "workspace-2",
    ]


def test_an_address_taken_at_the_same_moment_is_tried_again(owner, monkeypatch):
    create_workspace(owner, "Shop")
    answers = iter(["shop", "shop-2"])
    monkeypatch.setattr(services, "free_slug", lambda name: next(answers))
    assert create_workspace(owner, "Shop").slug == "shop-2"


def test_the_database_refuses_a_shared_address(owner):
    first = create_workspace(owner, "Shop")
    second = create_workspace(owner, "Other")
    with pytest.raises(IntegrityError), transaction.atomic():
        Workspace.objects.filter(pk=second.pk).update(slug=first.slug)


def test_the_migration_separates_businesses_that_shared_an_address(owner):
    made = [create_workspace(owner, f"Shop {n}") for n in range(4)]
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("ALTER TABLE tenancy_workspace DROP CONSTRAINT workspace_slug_unique")
    statuses = ["archived", "setup", "active", "setup"]
    for workspace, status in zip(made, statuses, strict=True):
        slug = "shop-2" if workspace is made[3] else "shop"
        Workspace.objects.filter(pk=workspace.pk).update(slug=slug, status=status)
    for workspace in made[1:3]:
        Notification.objects.create(
            user=owner, workspace=workspace, kind="x", title="Ready", link="/w/shop/review"
        )
    migration = import_module("apps.tenancy.migrations.0007_workspace_slug_unique")
    migration.give_each_its_own(apps, None)
    slugs = [Workspace.objects.get(pk=w.pk).slug for w in made]
    # The one in use keeps the address; "shop-2" was already someone else's.
    assert slugs == ["shop-4", "shop-3", "shop", "shop-2"]
    links = Notification.objects.order_by("id").values_list("link", flat=True)
    assert list(links) == ["/w/shop-3/review", "/w/shop/review"]
