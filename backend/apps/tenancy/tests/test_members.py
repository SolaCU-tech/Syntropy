"""Members, roles, table access and invitations (spec sections 5 and 15)."""

import re
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.storage.testing import CUSTOMERS, SALES
from apps.tenancy.models import Invitation, Membership

pytestmark = pytest.mark.django_db


def ws(workspace, path=""):
    return f"/api/workspaces/{workspace.id}/{path}"


@pytest.fixture
def invite(workspace, client_for, owner, store, django_capture_on_commit_callbacks):
    """Invite someone as the owner; returns (response, token from the email)."""

    def send(email="bola@example.com", role="editor", table_access=None, by=None):
        mail.outbox.clear()
        with django_capture_on_commit_callbacks(execute=True):
            response = client_for(by or owner).post(
                ws(workspace, "members/invite/"),
                {"email": email, "role": role, "table_access": table_access},
                format="json",
            )
        token = None
        if mail.outbox:
            token = re.search(r"/invite/([\w-]+)", mail.outbox[0].body).group(1)
        return response, token

    return send


def test_owner_invites_an_editor_to_some_tables(invite, workspace, owner, client_for):
    response, token = invite(table_access=[SALES])
    assert response.status_code == 201, response.data
    pending = response.data["invitations"]
    assert [(i["email"], i["role"], i["table_access"]) for i in pending] == [
        ("bola@example.com", "editor", [SALES])
    ]
    assert token and mail.outbox[0].to == ["bola@example.com"]
    invitation = Invitation.objects.get()
    assert invitation.token_hash != token  # only a hash is stored
    assert AuditEvent.objects.filter(kind="member_invited").count() == 1


def test_accepting_joins_with_the_invited_role_and_tables(invite, workspace, client_for, make_user):
    _, token = invite(table_access=[SALES])
    preview = client_for().get(f"/api/invitations/{token}/")
    assert preview.status_code == 200
    assert preview.data["workspace_name"] == workspace.name
    assert preview.data["role"] == "editor"

    wrong = make_user("someone", email="someone@example.com")
    refused = client_for(wrong).post("/api/invitations/accept/", {"token": token}, format="json")
    assert refused.status_code == 403
    assert "bola@example.com" in refused.data["message"]

    bola = make_user("bola", email="Bola@Example.com")
    joined = client_for(bola).post("/api/invitations/accept/", {"token": token}, format="json")
    assert joined.status_code == 200, joined.data
    assert joined.data["role"] == "editor"
    assert joined.data["table_access"] == [SALES]
    assert Membership.objects.get(user=bola).allowed_tables == {SALES}
    # A used invitation can't be used again.
    again = client_for(bola).post("/api/invitations/accept/", {"token": token}, format="json")
    assert again.status_code == 404
    assert AuditEvent.objects.filter(kind="member_joined").count() == 1


def test_expired_and_revoked_invitations(invite, workspace, client_for, owner, make_user):
    _, token = invite()
    Invitation.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    bola = make_user("bola", email="bola@example.com")
    expired = client_for(bola).post("/api/invitations/accept/", {"token": token}, format="json")
    assert expired.status_code == 400
    assert client_for().get(f"/api/invitations/{token}/").data["expired"] is True

    _, token = invite()  # a fresh invitation replaces the old one
    assert Invitation.objects.count() == 1
    revoked = client_for(owner).delete(ws(workspace, f"invitations/{Invitation.objects.get().id}/"))
    assert revoked.status_code == 204
    assert client_for().get(f"/api/invitations/{token}/").status_code == 404
    assert AuditEvent.objects.filter(kind="invite_revoked").count() == 1


def test_invitation_checks(invite, add_member, client_for, workspace):
    existing = add_member("viewer")
    existing.email = "viewer@example.com"
    existing.save()
    assert invite(email="viewer@example.com")[0].status_code == 400
    assert invite(role="owner")[0].status_code == 400
    assert invite(table_access=[])[0].status_code == 400
    assert invite(table_access=["tbl_nope"])[0].status_code == 400
    # Owners and admins always see every table, whatever is sent.
    response, _ = invite(email="ada@example.com", role="admin", table_access=[SALES])
    assert response.status_code == 201
    assert Invitation.objects.get(email="ada@example.com").table_access is None


def test_only_the_owner_makes_admins_and_members_cant_manage(invite, add_member, workspace):
    admin = add_member("admin")
    assert invite(role="admin", by=admin)[0].status_code == 403
    assert invite(role="editor", by=admin)[0].status_code == 201
    for role in ("editor", "viewer"):
        assert invite(email="x@example.com", by=add_member(role))[0].status_code == 403


def test_change_and_remove_members(workspace, owner, add_member, client_for, store):
    editor = add_member("editor")
    admin = add_member("admin")
    member = Membership.objects.get(user=editor)
    as_owner = client_for(owner)

    changed = as_owner.patch(
        ws(workspace, f"members/{member.pk}/"),
        {"role": "viewer", "table_access": [SALES, CUSTOMERS]},
        format="json",
    )
    assert changed.status_code == 200, changed.data
    member.refresh_from_db()
    assert (member.role, member.table_access) == ("viewer", [CUSTOMERS, SALES])
    row = next(m for m in changed.data["members"] if m["id"] == member.pk)
    assert row["table_access"] == [CUSTOMERS, SALES]

    # Only the role changes; table access stays.
    as_owner.patch(ws(workspace, f"members/{member.pk}/"), {"role": "editor"}, format="json")
    member.refresh_from_db()
    assert (member.role, member.table_access) == ("editor", [CUSTOMERS, SALES])
    # Back to every table.
    as_owner.patch(ws(workspace, f"members/{member.pk}/"), {"table_access": None}, format="json")
    member.refresh_from_db()
    assert member.table_access is None

    as_admin = client_for(admin)
    owner_row = Membership.objects.get(user=owner)
    admin_row = Membership.objects.get(user=admin)
    assert as_admin.delete(ws(workspace, f"members/{owner_row.pk}/")).status_code == 403
    assert (
        as_admin.patch(
            ws(workspace, f"members/{owner_row.pk}/"), {"role": "viewer"}, format="json"
        ).status_code
        == 403
    )
    assert as_owner.delete(ws(workspace, f"members/{admin_row.pk}/")).status_code == 204
    assert as_owner.delete(ws(workspace, f"members/{member.pk}/")).status_code == 204
    assert Membership.objects.filter(workspace=workspace).count() == 1
    kinds = list(AuditEvent.objects.values_list("kind", flat=True))
    assert kinds.count("member_changed") == 3
    assert kinds.count("member_removed") == 2


def test_member_list_is_for_managers(workspace, owner, add_member, client_for):
    viewer = add_member("viewer")
    body = client_for(owner).get(ws(workspace, "members/")).data
    assert [m["role"] for m in body["members"]] == ["owner", "viewer"]
    assert body["members"][0]["is_you"] is True
    assert client_for(viewer).get(ws(workspace, "members/")).status_code == 403


def test_owners_and_admins_rename_the_workspace(workspace, owner, add_member, client_for):
    url = ws(workspace)
    changed = client_for(owner).patch(
        url, {"name": "  Ade Stores ", "timezone": "Europe/London"}, format="json"
    )
    assert changed.status_code == 200, changed.data
    assert (changed.data["name"], changed.data["timezone"]) == ("Ade Stores", "Europe/London")
    event = AuditEvent.objects.get(kind="settings_changed")
    assert event.summary == "Changed the workspace name and time zone"
    assert client_for(owner).patch(url, {"timezone": "Mars/Base"}, format="json").status_code == 400
    assert (
        client_for(add_member("editor")).patch(url, {"name": "X"}, format="json").status_code == 403
    )


def test_changing_the_currency_updates_every_money_field(workspace, owner, store, client_for):
    from apps.schema_registry import registry

    before = registry.get_active_version(workspace)
    changed = client_for(owner).patch(ws(workspace), {"currency": "GHS"}, format="json")
    assert changed.status_code == 200, changed.data
    assert changed.data["currency"] == "GHS"
    after = registry.get_active_version(workspace)
    assert after.number == before.number + 1
    ssd = registry.to_ssd(after)
    money = [f for t in ssd.tables for f in t.fields if f.currency]
    assert money and all(f.currency == "GHS" for f in money)
    assert "currency" in AuditEvent.objects.filter(kind="settings_changed").last().summary
    bad = client_for(owner).patch(ws(workspace), {"currency": "ABC"}, format="json")
    assert bad.status_code == 400
    # The same currency again changes nothing.
    client_for(owner).patch(ws(workspace), {"currency": "GHS"}, format="json")
    assert registry.get_active_version(workspace).number == after.number
