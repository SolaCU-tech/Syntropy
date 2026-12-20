"""POST /api/workspaces/<id>/query/."""

import pytest

from apps.storage.testing import CUSTOMERS, customer_values

pytestmark = pytest.mark.django_db


def url(workspace):
    return f"/api/workspaces/{workspace.id}/query/"


def test_any_member_can_ask_and_strangers_cant(
    store, owner, workspace, add_member, client_for, make_user
):
    store.create(CUSTOMERS, customer_values(1), actor=owner)
    body = {"query": {"table": CUSTOMERS, "measures": [{"agg": "count"}]}}
    for user in (owner, add_member("viewer")):
        response = client_for(user).post(url(workspace), body, format="json")
        assert response.status_code == 200, response.data
        assert response.data["rows"] == [{"m0": 1}]
        assert response.data["columns"][0]["label"] == "Number of customers"
    assert (
        client_for(make_user("stranger")).post(url(workspace), body, format="json").status_code
        == 404
    )


def test_a_bad_query_explains_itself(store, owner, workspace, client_for):
    response = client_for(owner).post(
        url(workspace),
        {"query": {"table": CUSTOMERS, "measures": [{"agg": "sum", "field": "fld_customer_name"}]}},
        format="json",
    )
    assert response.status_code == 400
    assert response.data["code"] == "invalid_query"
    assert "measures.0" in response.data["details"]


def test_no_structure_yet(workspace, owner, client_for):
    response = client_for(owner).post(
        url(workspace),
        {"query": {"table": CUSTOMERS, "measures": [{"agg": "count"}]}},
        format="json",
    )
    assert response.status_code == 404
    assert response.data["code"] == "no_active_schema"
