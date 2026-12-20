"""The audit trail and the Activity timeline (spec sections 11 and 18)."""

import pytest

from apps.audit.models import AuditEvent
from apps.storage.testing import CUSTOMERS, SALES
from apps.tenancy.models import Membership

pytestmark = pytest.mark.django_db


def url(workspace, query=""):
    return f"/api/workspaces/{workspace.id}/activity/{query}"


def test_record_changes_are_recorded_with_who_and_what(store, owner, make_customer):
    customer = make_customer(fld_customer_name="Bisi", fld_customer_area="Ikeja")
    store.update(
        CUSTOMERS,
        customer.id,
        {"fld_customer_area": "Yaba"},
        expected_version=customer.version,
        actor=owner,
    )
    store.delete(CUSTOMERS, customer.id, actor=owner)
    events = list(AuditEvent.objects.filter(record_id=customer.id).order_by("created_at"))
    assert [e.kind for e in events] == ["record_created", "record_updated", "record_deleted"]
    assert events[0].summary == "Added customer Bisi"
    assert events[0].actor == owner and events[0].table_id == CUSTOMERS
    assert list(events[1].data["changed"]) == ["fld_customer_area"]
    assert events[1].data["changed"]["fld_customer_area"][1] == "Yaba"


def test_publishing_a_structure_is_recorded(store):
    assert AuditEvent.objects.filter(kind="schema_published").count() == 1


def test_activity_filters_and_record_history(store, workspace, owner, client_for, make_customer):
    first = make_customer()
    make_customer()
    client = client_for(owner)
    everything = client.get(url(workspace)).data
    assert everything["count"] == 3  # the structure and two customers
    assert everything["results"][0]["actor"]["name"] == owner.get_username()

    records = client.get(url(workspace, "?group=records")).data
    assert {e["kind"] for e in records["results"]} == {"record_created"}
    history = client.get(url(workspace, f"?record={first.id}")).data
    assert [e["record_id"] for e in history["results"]] == [str(first.id)]
    assert client.get(url(workspace, "?record=not-a-uuid")).data["count"] == 0
    assert client.get(url(workspace, f"?actor={owner.pk}")).data["count"] == 3
    assert client.get(url(workspace, "?page_size=1")).data["next"]


def test_limited_members_see_their_tables_and_no_member_events(
    store, workspace, owner, add_member, client_for, make_customer, make_sale
):
    make_customer()
    make_sale()
    clerk = add_member("editor", "clerk")
    Membership.objects.filter(user=clerk).update(table_access=[SALES])
    viewer = add_member("viewer")
    AuditEvent.objects.create(workspace=workspace, kind="member_invited", summary="Invited x")

    seen = client_for(clerk).get(url(workspace)).data["results"]
    assert seen and {e["table_id"] for e in seen} == {SALES}
    kinds = {e["kind"] for e in client_for(viewer).get(url(workspace)).data["results"]}
    assert "member_invited" not in kinds
    kinds = {e["kind"] for e in client_for(owner).get(url(workspace)).data["results"]}
    assert "member_invited" in kinds


def test_reports_saved_and_deleted_are_recorded(store, workspace, owner, client_for):
    client = client_for(owner)
    body = {"title": "Sales count", "query": {"table": SALES, "measures": [{"agg": "count"}]}}
    created = client.post(f"/api/workspaces/{workspace.id}/reports/", body, format="json")
    assert created.status_code == 201, created.data
    rid = created.data["id"]
    client.patch(f"/api/workspaces/{workspace.id}/reports/{rid}/", {"pinned": True}, format="json")
    client.delete(f"/api/workspaces/{workspace.id}/reports/{rid}/")
    kinds = list(
        AuditEvent.objects.filter(kind__startswith="report").values_list("kind", flat=True)
    )
    assert sorted(kinds) == ["report_deleted", "report_saved"]  # pinning isn't news
