"""Per-table access for editors and viewers (spec section 5): hidden tables act as missing."""

import pytest

from apps.insights.services import refresh
from apps.reports.models import Report
from apps.reports.starters import create_starter_reports
from apps.storage.testing import CUSTOMERS, PAYMENTS, PRODUCTS, SALES
from apps.tenancy.models import Membership

pytestmark = pytest.mark.django_db


def starters(store, owner):
    create_starter_reports(store.workspace, store.schema.ssd, version=1, user=owner)
    return {r.starter_key: r for r in Report.objects.filter(workspace=store.workspace)}


@pytest.fixture
def clerk(add_member, store):
    """An editor who may only see Sales."""
    user = add_member("editor", "clerk")
    Membership.objects.filter(user=user).update(table_access=[SALES])
    return user


def ws(workspace, path=""):
    return f"/api/workspaces/{workspace.id}/{path}"


def test_owners_and_admins_always_see_every_table(workspace, owner, add_member, store):
    admin = add_member("admin")
    Membership.objects.filter(user=admin).update(table_access=[SALES])
    for user in (owner, admin):
        assert Membership.objects.get(user=user).allowed_tables is None


def test_workspace_says_which_tables_a_member_has(workspace, client_for, clerk, owner):
    assert client_for(clerk).get(ws(workspace)).data["table_access"] == [SALES]
    assert client_for(owner).get(ws(workspace)).data["table_access"] is None


def test_hidden_tables_look_missing_for_records(workspace, client_for, clerk, make_sale):
    sale = make_sale()
    client = client_for(clerk)
    tables = client.get(ws(workspace, "tables/")).data
    ids = {t["table_id"] for t in tables}
    assert ids == {SALES}
    assert client.get(ws(workspace, f"tables/{SALES}/records/")).status_code == 200
    assert client.get(ws(workspace, f"tables/{SALES}/records/{sale.id}/")).status_code == 200
    for hidden in (CUSTOMERS, PRODUCTS):
        response = client.get(ws(workspace, f"tables/{hidden}/records/"))
        assert response.status_code == 404
        assert response.data["code"] == "table_not_found"
    assert (
        client.post(
            ws(workspace, f"tables/{PRODUCTS}/records/"), {"values": {}}, format="json"
        ).status_code
        == 404
    )


def test_linked_titles_can_be_looked_up_but_unlinked_tables_cannot(
    workspace, client_for, clerk, make_product
):
    make_product()
    client = client_for(clerk)
    # Sales link to products and customers, so the sale form can name and pick them.
    assert client.get(ws(workspace, f"tables/{PRODUCTS}/lookup/")).status_code == 200
    assert client.get(ws(workspace, f"tables/{CUSTOMERS}/lookup/")).status_code == 200
    # Payments link to sales, not the other way round: nothing to look up.
    assert client.get(ws(workspace, f"tables/{PAYMENTS}/lookup/")).status_code == 404


def test_queries_stay_inside_the_allowed_tables(workspace, client_for, clerk, make_sale):
    make_sale()
    client = client_for(clerk)

    def ask(query):
        return client.post(ws(workspace, "query/"), {"query": query}, format="json")

    assert ask({"table": SALES, "measures": [{"agg": "count"}]}).status_code == 200
    # Grouping by the linked product shows its title, which the clerk may read.
    by_product = ask(
        {
            "table": SALES,
            "measures": [{"agg": "count"}],
            "group_by": [{"field": "fld_sale_product"}],
        }
    )
    assert by_product.status_code == 200, by_product.data
    refused = ask({"table": CUSTOMERS, "measures": [{"agg": "count"}]})
    assert refused.status_code == 400
    # Other fields of a linked table are not the clerk's to read.
    through = ask(
        {
            "table": SALES,
            "measures": [{"agg": "count"}],
            "group_by": [{"field": "fld_customer_area", "via": ["fld_sale_customer"]}],
        }
    )
    assert through.status_code == 400
    assert "access" in str(through.data)


def test_reports_and_insights_on_hidden_tables_are_left_out(
    workspace, client_for, clerk, store, owner, make_sale
):
    made = starters(store, owner)
    make_sale()
    refresh(workspace)
    client = client_for(clerk)
    titles = {r["id"] for r in client.get(ws(workspace, "reports/")).data}
    visible = {str(r.id) for r in made.values() if r.query["table"] == SALES}
    assert titles == visible
    hidden = next(r for r in made.values() if r.query["table"] != SALES)
    assert client.get(ws(workspace, f"reports/{hidden.id}/")).status_code == 404
    assert client.post(ws(workspace, f"reports/{hidden.id}/run/"), {}).status_code == 404
    for card in client.get(ws(workspace, "insights/")).data:
        assert card["query"]["table"] == SALES
    assert client.get(ws(workspace, "kpis/")).status_code == 200


def test_sync_refuses_hidden_tables(workspace, client_for, clerk):
    response = client_for(clerk).post(
        ws(workspace, "sync/"),
        {
            "operations": [
                {
                    "idempotency_key": "00000000-0000-0000-0000-000000000001",
                    "op": "create",
                    "table_id": CUSTOMERS,
                    "record_id": "00000000-0000-0000-0000-0000000000aa",
                    "schema_version": 1,
                    "values": {"fld_customer_name": "Ade"},
                }
            ]
        },
        format="json",
    )
    assert response.status_code == 404
