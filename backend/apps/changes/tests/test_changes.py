"""The approval engine: preview, approve, stale bases, failures, decline, later and undo."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.changes import engine
from apps.changes.models import ChangeProposal
from apps.changes.operations import ChangeError
from apps.reports.models import Report
from apps.schema_registry import registry
from apps.storage.store import get_record_store
from apps.storage.testing import CUSTOMERS, SALES

pytestmark = pytest.mark.django_db


@pytest.fixture
def sales(store, owner, make_customer, make_product):
    customer = make_customer(fld_customer_name="Mama Nkechi")
    product = make_product()
    made = []
    for i in range(3):
        made.append(
            store.create(
                SALES,
                {
                    "fld_sale_date": f"2025-06-0{i + 1}",
                    "fld_sale_customer": str(customer.id),
                    "fld_sale_product": str(product.id),
                    "fld_sale_quantity": 1,
                    "fld_sale_unit_price": "1000.00",
                    "fld_sale_total_amount": "1000.00",
                    "fld_sale_amount_paid": "0.00",
                    "fld_sale_payment_status": "unpaid",
                },
                actor=owner,
            )
        )
    return {"customer": customer, "product": product, "sales": made}


def delivery_fee(sales, **extra):
    fill = {str(s.id): "500.00" for s in sales["sales"][:2]}
    return [
        {
            "op": "add_field",
            "table": SALES,
            "field": {"label": "Delivery fee", "type": "money"},
            "fill": fill,
            **extra,
        }
    ]


def fields_of(workspace, table_id):
    return [f.label for f in get_record_store(workspace).schema.table(table_id).fields]


def test_a_new_field_previews_applies_and_undoes(store, owner, workspace, sales):
    proposal = engine.propose(
        workspace,
        kind="structure",
        title="Add a delivery fee to sales",
        operations=delivery_fee(sales),
        evidence=["2 sales notes mention a delivery fee"],
    )
    impact = proposal.impact
    assert impact["lines"][0] == (
        "Adds a Delivery fee field to Sales. It is filled in on 2 records."
    )
    assert impact["lines"][-1] == "The other 1 records stay as they are."
    assert impact["forms"] == ["The sale form gets a Delivery fee box."]
    assert impact["records"] == {"changed": 2, "unchanged": 1}
    assert impact["tables"][0]["after"][-1] == "Delivery fee"
    assert "Delivery fee" not in impact["tables"][0]["before"]
    assert impact["examples"][0]["before"] == "(empty)"
    assert impact["examples"][0]["after"] == "500.00"
    assert proposal.risk == "medium"
    before = registry.get_active_version(workspace).number

    engine.approve(proposal, owner)
    proposal.refresh_from_db()
    assert proposal.status == "applied"
    assert proposal.applied_version.number == before + 1
    assert "Delivery fee" in fields_of(workspace, SALES)
    fid = proposal.operations[0]["field"]["field_id"]
    fresh = get_record_store(workspace)
    values = [fresh.get(SALES, s.id).values.get(fid) for s in sales["sales"]]
    assert values == ["500.00", "500.00", None]
    assert AuditEvent.objects.filter(kind="change_applied").count() == 1

    assert engine.blockers(proposal) == []
    engine.undo(proposal, owner)
    proposal.refresh_from_db()
    assert proposal.status == "undone"
    assert "Delivery fee" not in fields_of(workspace, SALES)
    assert all(fid not in r.data for r in get_record_store(workspace).queryset(SALES))
    assert AuditEvent.objects.filter(kind="change_undone").count() == 1


def test_a_proposal_built_on_an_old_structure_is_checked_again(store, owner, workspace, sales):
    first = engine.propose(workspace, kind="structure", title="Fee", operations=delivery_fee(sales))
    other = engine.propose(
        workspace,
        kind="structure",
        title="Add a VIP choice",
        operations=[
            {
                "op": "add_choice",
                "table": SALES,
                "field": "fld_sale_payment_method",
                "label": "Mobile money",
            }
        ],
    )
    engine.approve(other, owner)
    with pytest.raises(engine.StaleProposal):
        engine.approve(first, owner)
    first.refresh_from_db()
    assert first.status == "pending"
    assert first.base_version == registry.get_active_version(workspace)
    engine.approve(first, owner)
    assert {"Delivery fee", "Paid by"} <= set(fields_of(workspace, SALES))


def test_a_failed_change_keeps_nothing(store, owner, workspace, sales):
    sale = sales["sales"][0]
    proposal = engine.propose(
        workspace,
        kind="data_fix",
        title="Bad",
        operations=[
            {"op": "add_field", "table": SALES, "field": {"label": "Rating", "type": "integer"}},
            {
                "op": "set_values",
                "table": SALES,
                "changes": [
                    {
                        "record": str(sale.id),
                        "field": "fld_sale_quantity",
                        "before": 1,
                        "after": "lots",
                    }
                ],
            },
        ],
    )
    version = registry.get_active_version(workspace).number
    with pytest.raises(ChangeError):
        engine.approve(proposal, owner)
    proposal.refresh_from_db()
    assert proposal.status == "failed" and proposal.error
    assert registry.get_active_version(workspace).number == version
    assert "Rating" not in fields_of(workspace, SALES)
    assert AuditEvent.objects.filter(kind="change_failed").exists()


def test_a_data_fix_leaves_values_edited_since_and_undoes(store, owner, workspace, sales):
    a, b = (s.id for s in sales["sales"][:2])
    proposal = engine.propose(
        workspace,
        kind="data_fix",
        title="Mark two sales paid",
        operations=[
            {
                "op": "set_values",
                "table": SALES,
                "changes": [
                    {
                        "record": str(a),
                        "field": "fld_sale_payment_status",
                        "before": "unpaid",
                        "after": "paid",
                    },
                    {
                        "record": str(b),
                        "field": "fld_sale_payment_status",
                        "before": "unpaid",
                        "after": "paid",
                    },
                ],
            }
        ],
    )
    assert proposal.impact["lines"][0] == "Changes Payment on 2 Sales records."
    assert proposal.impact["examples"][0]["before"] == "Owing"
    assert proposal.impact["examples"][0]["after"] == "Paid"
    # Someone edits one of them before the owner approves.
    current = store.get(SALES, b)
    store.update(
        SALES,
        b,
        {"fld_sale_payment_status": "part_paid"},
        expected_version=current.version,
        actor=owner,
    )
    engine.approve(proposal, owner)
    assert store.get(SALES, a).values["fld_sale_payment_status"] == "paid"
    assert store.get(SALES, b).values["fld_sale_payment_status"] == "part_paid"
    proposal.refresh_from_db()
    assert len(proposal.undo["replaced"]) == 1

    engine.undo(proposal, owner)
    assert store.get(SALES, a).values["fld_sale_payment_status"] == "unpaid"
    assert store.get(SALES, b).values["fld_sale_payment_status"] == "part_paid"


def test_a_new_table_and_link_then_undo_is_refused_once_used(store, owner, workspace, sales):
    sale = sales["sales"][0]
    proposal = engine.propose(
        workspace,
        kind="structure",
        title="Track riders",
        operations=[
            {
                "op": "add_table",
                "label": "Riders",
                "title": {"label": "Name", "type": "text"},
                "fields": [{"label": "Phone", "type": "text"}],
            }
        ],
    )
    engine.approve(proposal, owner)
    riders = proposal.operations[0]["table_id"]
    link = engine.propose(
        workspace,
        kind="structure",
        title="Link sales to riders",
        operations=[{"op": "add_link", "table": SALES, "label": "Rider", "to_table": riders}],
    )
    assert link.impact["forms"] == ["The sale form lets you pick a Rider."]
    engine.approve(link, owner)
    link.refresh_from_db()
    store = get_record_store(workspace)
    rider = store.create(riders, {proposal.operations[0]["title"]["field_id"]: "Tunde"})
    field = link.operations[0]["field_id"]
    current = store.get(SALES, sale.id)
    store.update(SALES, sale.id, {field: str(rider.id)}, expected_version=current.version)

    assert engine.blockers(link) == ["1 records have a Rider picked since."]
    with pytest.raises(ChangeError, match="can't be undone"):
        engine.undo(link, owner)
    proposal.refresh_from_db()
    assert "1 records have been added to Riders." in engine.blockers(proposal)
    assert "Another field or link uses it now." in engine.blockers(proposal)


def test_undo_is_refused_while_a_report_uses_the_new_field(store, owner, workspace, sales):
    proposal = engine.propose(
        workspace, kind="structure", title="Fee", operations=delivery_fee(sales)
    )
    engine.approve(proposal, owner)
    proposal.refresh_from_db()
    fid = proposal.operations[0]["field"]["field_id"]
    Report.objects.create(
        workspace=workspace,
        title="Delivery fees",
        query={"table": SALES, "measures": [{"agg": "sum", "field": fid}]},
    )
    assert engine.blockers(proposal) == ["The report Delivery fees uses it."]


def test_a_choice_in_use_is_not_undone(store, owner, workspace, sales):
    proposal = engine.propose(
        workspace,
        kind="structure",
        title="Add mobile money",
        operations=[
            {
                "op": "add_choice",
                "table": SALES,
                "field": "fld_sale_payment_method",
                "label": "Mobile money",
            }
        ],
    )
    engine.approve(proposal, owner)
    proposal.refresh_from_db()
    sale = sales["sales"][0]
    store = get_record_store(workspace)
    current = store.get(SALES, sale.id)
    store.update(
        SALES,
        sale.id,
        {"fld_sale_payment_method": "mobile_money"},
        expected_version=current.version,
    )
    assert engine.blockers(proposal) == ["1 records use the choice Mobile money."]


def test_proposals_that_clash_or_repeat_are_not_made(store, owner, workspace, sales):
    with pytest.raises(ChangeError, match="already has one called Notes"):
        engine.propose(
            workspace,
            kind="structure",
            title="Notes again",
            operations=[
                {"op": "add_field", "table": SALES, "field": {"label": "notes", "type": "text"}}
            ],
        )
    ops = [{"op": "add_field", "table": CUSTOMERS, "field": {"label": "Email", "type": "text"}}]
    first = engine.propose(
        workspace, kind="structure", title="Email", operations=ops, dedupe_key="email"
    )
    assert first is not None
    assert (
        engine.propose(
            workspace, kind="structure", title="Email", operations=ops, dedupe_key="email"
        )
        is None
    )
    engine.decline(first, owner)
    assert (
        engine.propose(
            workspace, kind="structure", title="Email", operations=ops, dedupe_key="email"
        )
        is None
    )


def test_later_comes_back_after_a_week(store, owner, workspace, sales):
    proposal = engine.propose(
        workspace, kind="structure", title="Fee", operations=delivery_fee(sales)
    )
    engine.later(proposal, owner)
    assert engine.wake_later(workspace) == 0
    ChangeProposal.objects.filter(pk=proposal.pk).update(
        later_until=timezone.now() - timedelta(minutes=1)
    )
    assert engine.wake_later(workspace) == 1
    proposal.refresh_from_db()
    assert proposal.status == "pending"


def url(workspace, suffix=""):
    return f"/api/workspaces/{workspace.id}/changes/{suffix}"


def test_api_roles(store, owner, workspace, sales, client_for, add_member):
    proposal = engine.propose(
        workspace, kind="structure", title="Fee", operations=delivery_fee(sales)
    )
    admin = client_for(add_member("admin"))
    listed = admin.get(url(workspace)).data
    assert [p["title"] for p in listed] == ["Fee"]
    assert listed[0]["impact"]["records"] == {"changed": 2, "unchanged": 1}
    assert admin.post(url(workspace, f"{proposal.id}/approve/")).status_code == 403
    assert client_for(add_member("editor")).get(url(workspace)).status_code == 403

    response = client_for(owner).post(url(workspace, f"{proposal.id}/approve/"))
    assert response.status_code == 200
    assert response.data["status"] == "applied"
    assert response.data["can_undo"] is True
    again = client_for(owner).post(url(workspace, f"{proposal.id}/approve/"))
    assert again.status_code == 400 and again.data["code"] == "change_refused"
    assert client_for(owner).get(url(workspace, "?status=done")).data[0]["status"] == "applied"
    assert client_for(owner).post(url(workspace, f"{proposal.id}/undo/")).data["status"] == "undone"


def test_api_stale_answers_409_with_the_new_preview(store, owner, workspace, sales, client_for):
    first = engine.propose(workspace, kind="structure", title="Fee", operations=delivery_fee(sales))
    other = engine.propose(
        workspace,
        kind="structure",
        title="Email",
        operations=[
            {"op": "add_field", "table": CUSTOMERS, "field": {"label": "Email", "type": "text"}}
        ],
    )
    engine.approve(other, owner)
    response = client_for(owner).post(url(workspace, f"{first.id}/approve/"))
    assert response.status_code == 409
    assert response.data["code"] == "structure_changed"
    assert response.data["proposal"]["status"] == "pending"
