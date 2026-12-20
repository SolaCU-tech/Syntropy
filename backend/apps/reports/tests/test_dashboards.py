"""Custom dashboards (FR-24): reports on a grid with one date range."""

import pytest

from apps.reports.models import Dashboard, Report
from apps.storage.testing import CUSTOMERS, SALES
from apps.tenancy.models import Membership

pytestmark = pytest.mark.django_db


def url(workspace, suffix=""):
    return f"/api/workspaces/{workspace.id}/dashboards/{suffix}"


def report(workspace, table, title):
    return Report.objects.create(
        workspace=workspace, title=title, query={"table": table, "measures": [{"agg": "count"}]}
    )


def test_create_arrange_and_delete(store, owner, workspace, client_for, add_member):
    sales = report(workspace, SALES, "Sales count")
    people = report(workspace, CUSTOMERS, "Customer count")
    client = client_for(owner)
    made = client.post(
        url(workspace),
        {"title": "Monday", "tiles": [{"report": str(sales.id), "x": 0, "y": 0, "w": 6, "h": 4}]},
        format="json",
    )
    assert made.status_code == 201, made.data
    assert made.data["period"] == "this_month"
    did = made.data["id"]
    moved = client.patch(
        url(workspace, f"{did}/"),
        {
            "period": "last_month",
            "tiles": [
                {"report": str(sales.id), "x": 6, "y": 0, "w": 6, "h": 4},
                {"report": str(people.id), "x": 0, "y": 0, "w": 6, "h": 3},
            ],
        },
        format="json",
    )
    assert moved.status_code == 200, moved.data
    assert [t["x"] for t in moved.data["tiles"]] == [6, 0]
    assert moved.data["period"] == "last_month"

    bad = client.patch(
        url(workspace, f"{did}/"),
        {"tiles": [{"report": str(sales.id), "x": 8, "y": 0, "w": 6, "h": 4}]},
        format="json",
    )
    assert bad.status_code == 400
    assert (
        client.post(url(workspace), {"title": "x", "period": "custom"}, format="json").status_code
        == 400
    )

    # A deleted report's tile goes away.
    people.delete()
    assert len(client.get(url(workspace, f"{did}/")).data["tiles"]) == 1

    viewer = client_for(add_member("viewer"))
    assert viewer.get(url(workspace)).status_code == 200
    assert viewer.post(url(workspace), {"title": "Mine"}, format="json").status_code == 403
    assert client.delete(url(workspace, f"{did}/")).status_code == 204
    assert not Dashboard.objects.exists()


def test_an_editor_sees_and_keeps_only_their_tables(
    store, owner, workspace, client_for, add_member
):
    sales = report(workspace, SALES, "Sales count")
    people = report(workspace, CUSTOMERS, "Customer count")
    dashboard = Dashboard.objects.create(
        workspace=workspace,
        title="Shared",
        tiles=[
            {"report": str(sales.id), "x": 0, "y": 0, "w": 6, "h": 4},
            {"report": str(people.id), "x": 6, "y": 0, "w": 6, "h": 4},
        ],
    )
    editor = add_member("editor")
    Membership.objects.filter(user=editor).update(table_access=[SALES])
    client = client_for(editor)
    seen = client.get(url(workspace, f"{dashboard.id}/")).data
    assert [t["report"] for t in seen["tiles"]] == [str(sales.id)]
    moved = client.patch(
        url(workspace, f"{dashboard.id}/"),
        {"tiles": [{"report": str(sales.id), "x": 0, "y": 4, "w": 12, "h": 4}]},
        format="json",
    )
    assert moved.status_code == 200
    dashboard.refresh_from_db()
    # The customers tile the editor can't see is still there for everyone else.
    assert {t["report"] for t in dashboard.tiles} == {str(sales.id), str(people.id)}
    sneaky = client.patch(
        url(workspace, f"{dashboard.id}/"),
        {"tiles": [{"report": str(people.id), "x": 0, "y": 0, "w": 6, "h": 4}]},
        format="json",
    )
    assert sneaky.status_code == 404
