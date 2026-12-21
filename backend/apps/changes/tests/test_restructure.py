"""Restructuring (Phase 7 step 5): rename, retire, change type, move and split, each previewed
against every record, refused when the data doesn't allow it, applied and undone."""

import pytest
from django.urls import reverse

from apps.changes import engine
from apps.changes.models import ChangeProposal
from apps.changes.operations import ChangeError
from apps.reports.models import Report
from apps.storage.models import BusinessRecord, RecordRelationship
from apps.storage.store import get_record_store
from apps.storage.testing import CUSTOMERS, SALES

pytestmark = pytest.mark.django_db

NOTES = "fld_sale_notes"


@pytest.fixture
def sale(make_sale, make_product):
    product = make_product()

    def make(notes=None, customer=None, **values):
        extra = {NOTES: notes} if notes is not None else {}
        return make_sale(product=product, customer=customer, **extra, **values)

    return make


def propose(workspace, op):
    from apps.changes.restructure import title_for

    _v, doc = engine._document(workspace)
    from apps.changes.operations import parse

    return engine.propose(
        workspace,
        kind="structure",
        title=title_for(doc, parse([op])[0]),
        operations=[op],
    )


def table(workspace, table_id):
    return get_record_store(workspace).schema.table(table_id)


def labels(workspace, table_id):
    return [f.label for f in table(workspace, table_id).fields]


def data(record):
    return BusinessRecord.objects.get(id=record.id).data


def test_rename_a_field_and_undo(workspace, owner, sale):
    sale("hello")
    p = propose(workspace, {"op": "rename", "table": SALES, "field": NOTES, "label": "Remarks"})
    assert p.title == "Rename Notes to Remarks"
    assert p.risk == "low"
    assert p.impact["lines"][0] == "Renames Notes in Sales to Remarks."
    engine.approve(p, owner)
    assert "Remarks" in labels(workspace, SALES)
    engine.undo(p, owner)
    assert "Notes" in labels(workspace, SALES)
    assert "Remarks" not in labels(workspace, SALES)


def test_retire_keeps_the_values_and_undo_brings_them_back(workspace, owner, sale):
    a, b, _c = sale("call first"), sale("gate 2"), sale()
    p = propose(workspace, {"op": "retire_field", "table": SALES, "field": NOTES})
    assert p.title == "Retire Notes from Sales"
    assert p.impact["records"]["changed"] == 2
    assert "The 2 values already typed are kept with this change" in p.impact["lines"][1]
    engine.approve(p, owner)
    assert "Notes" not in labels(workspace, SALES)
    assert NOTES not in data(a)
    # The record can still be edited under the new structure.
    store = get_record_store(workspace)
    current = store.get(SALES, a.id)
    store.update(
        SALES, a.id, {"fld_sale_quantity": 5}, expected_version=current.version, actor=owner
    )

    engine.undo(p, owner)
    assert "Notes" in labels(workspace, SALES)
    assert data(a)[NOTES] == "call first"
    assert data(b)[NOTES] == "gate 2"
    assert data(a)["fld_sale_quantity"] == 5


def test_retire_is_refused_while_a_report_uses_the_field(workspace, owner, sale):
    sale("x")
    Report.objects.create(
        workspace=workspace,
        title="Notes list",
        query={"table": SALES, "select": [{"field": NOTES}]},
        schema_version=1,
    )
    with pytest.raises(ChangeError, match="The report Notes list uses it"):
        propose(workspace, {"op": "retire_field", "table": SALES, "field": NOTES})


def test_the_name_field_cant_be_retired(workspace, store):
    with pytest.raises(ChangeError, match="names each customer"):
        propose(workspace, {"op": "retire_field", "table": CUSTOMERS, "field": "fld_customer_name"})


def test_text_becomes_numbers_and_back(workspace, owner, sale):
    a, b, c = sale("1,500"), sale("7"), sale("n/a")
    p = propose(workspace, {"op": "change_type", "table": SALES, "field": NOTES, "to": "integer"})
    assert p.title == "Make Notes a whole number"
    assert p.impact["records"]["changed"] == 3
    assert "All 3 values convert; 1 written as '-' or 'n/a' become empty." in p.impact["lines"][1]
    assert {e["before"]: e["after"] for e in p.impact["examples"]} == {
        "1,500": "1500",
        "n/a": "(empty)",
    }
    engine.approve(p, owner)
    assert data(a)[NOTES] == 1500
    assert data(b)[NOTES] == 7
    assert NOTES not in data(c)
    assert table(workspace, SALES).field_by_id(NOTES).type == "integer"

    engine.undo(p, owner)
    assert table(workspace, SALES).field_by_id(NOTES).type == "text"
    assert data(a)[NOTES] == "1,500"
    assert data(c)[NOTES] == "n/a"


def test_values_that_cant_convert_refuse_the_change(workspace, sale):
    sale("5"), sale("about 5"), sale("5k")
    with pytest.raises(ChangeError) as exc:
        propose(workspace, {"op": "change_type", "table": SALES, "field": NOTES, "to": "integer"})
    assert "2 Notes values can't become a whole number, for example 'about 5', '5k'" in str(
        exc.value
    )


def test_dates_are_read_in_the_order_the_values_show(workspace, owner, sale):
    a = sale("3/12/2026")
    sale("25/11/2026")
    p = propose(workspace, {"op": "change_type", "table": SALES, "field": NOTES, "to": "date"})
    assert p.operations[0]["date_order"] == "day_first"
    assert any("read day first (3 December)" in line for line in p.impact["lines"])
    engine.approve(p, owner)
    assert data(a)[NOTES] == "2026-12-03"


def test_money_with_pennies_wont_become_whole_numbers(workspace, sale):
    sale(fld_sale_unit_price="499.50")
    with pytest.raises(ChangeError, match="can't become a whole number, for example '499.50'"):
        propose(
            workspace,
            {"op": "change_type", "table": SALES, "field": "fld_sale_unit_price", "to": "integer"},
        )


def test_a_field_other_fields_are_worked_out_from_keeps_its_type(workspace, sale):
    sale()
    op = {"op": "change_type", "table": SALES, "field": "fld_sale_quantity", "to": "text"}
    with pytest.raises(ChangeError, match="In stock in Products is worked out from it"):
        propose(workspace, op)


def test_numbers_to_text_and_an_edit_since(workspace, owner, make_customer):
    field = "fld_customer_credit_limit"
    a = make_customer(**{field: "5000.00"})
    p = propose(workspace, {"op": "change_type", "table": CUSTOMERS, "field": field, "to": "text"})
    engine.approve(p, owner)
    assert data(a)[field] == "5000.00"
    store = get_record_store(workspace)
    current = store.get(CUSTOMERS, a.id)
    store.update(CUSTOMERS, a.id, {field: "lots"}, expected_version=current.version, actor=owner)
    assert engine.blockers(p) == [
        "1 Credit limit values typed since can't go back to an amount of money."
    ]
    store.update(
        CUSTOMERS, a.id, {field: "6,000"}, expected_version=current.version + 1, actor=owner
    )
    assert engine.blockers(p) == []
    engine.undo(p, owner)
    assert data(a)[field] == "6000.00"


def test_move_a_field_to_the_linked_customer(workspace, owner, sale, make_customer):
    ada, bola = make_customer(fld_customer_name="Ada"), make_customer(fld_customer_name="Bola")
    s1, s2 = sale("Lekki", customer=ada), sale("lekki ", customer=ada)
    s3, _s4 = sale("Yaba", customer=bola), sale(customer=bola)
    op = {"op": "move_fields", "table": SALES, "fields": [NOTES], "via": "fld_sale_customer"}
    p = propose(workspace, op)
    assert p.title == "Move Notes from Sales to Customers"
    assert p.impact["lines"][1].startswith("2 Customers records get their Notes; 3 Sales")
    assert {e["record"]: e["after"] for e in p.impact["examples"]} == {
        "Ada": "Lekki",
        "Bola": "Yaba",
    }
    engine.approve(p, owner)
    assert "Notes" not in labels(workspace, SALES)
    assert "Notes" in labels(workspace, CUSTOMERS)
    new_id = p.operations[0]["new_ids"][NOTES]
    assert data(ada)[new_id] == "Lekki"
    assert data(bola)[new_id] == "Yaba"
    assert NOTES not in data(s1)

    engine.undo(p, owner)
    assert data(s2)[NOTES] == "lekki "
    assert data(s3)[NOTES] == "Yaba"
    assert new_id not in data(ada)
    assert "Notes" not in labels(workspace, CUSTOMERS)


def test_move_is_refused_when_records_disagree(workspace, sale, make_customer):
    ada = make_customer(fld_customer_name="Ada")
    sale("Lekki", customer=ada), sale("Ajah", customer=ada)
    op = {"op": "move_fields", "table": SALES, "fields": [NOTES], "via": "fld_sale_customer"}
    with pytest.raises(ChangeError, match="Ada has Notes 'Lekki' and 'Ajah'"):
        propose(workspace, op)


def test_move_is_refused_when_a_value_has_nowhere_to_go(workspace, sale):
    sale("Lekki")
    op = {"op": "move_fields", "table": SALES, "fields": [NOTES], "via": "fld_sale_customer"}
    with pytest.raises(ChangeError, match="1 Sales records have Notes filled in but no Customer"):
        propose(workspace, op)


def test_split_names_into_their_own_table(workspace, owner, sale):
    s1, s2, s3, s4 = sale("GIG"), sale("gig "), sale("Kwik"), sale()
    op = {
        "op": "split_table",
        "table": SALES,
        "fields": [NOTES],
        "title": NOTES,
        "label": "Couriers",
        "link_label": "Courier",
    }
    p = propose(workspace, op)
    assert p.title == "Split Notes from Sales into Couriers"
    assert p.risk == "medium"
    assert p.impact["lines"][0] == (
        "Makes a new table, Couriers, with Notes from Sales: one record for each of the 2 "
        "different Notes values (GIG, Kwik)."
    )
    engine.approve(p, owner)
    applied = p.operations[0]
    couriers = BusinessRecord.objects.filter(workspace=workspace, table_id=applied["table_id"])
    assert sorted(r.data[applied["new_ids"][NOTES]] for r in couriers) == ["GIG", "Kwik"]
    assert labels(workspace, SALES)[-1] != "Notes"
    assert "Courier" in labels(workspace, SALES)
    links = RecordRelationship.objects.filter(relationship_id=applied["relationship_id"])
    assert links.count() == 3
    store = get_record_store(workspace)
    gig = next(r for r in couriers if r.data[applied["new_ids"][NOTES]] == "GIG")
    assert store.get(SALES, s2.id).values[applied["field_id"]] == str(gig.id)

    engine.undo(p, owner)
    assert data(s1)[NOTES] == "GIG"
    assert data(s3)[NOTES] == "Kwik"
    assert NOTES not in data(s4)
    assert not BusinessRecord.objects.filter(table_id=applied["table_id"]).exists()
    assert "Courier" not in labels(workspace, SALES)


def test_a_record_added_to_the_new_table_blocks_undo(workspace, owner, sale):
    sale("GIG")
    op = {
        "op": "split_table",
        "table": SALES,
        "fields": [NOTES],
        "title": NOTES,
        "label": "Couriers",
    }
    p = propose(workspace, op)
    engine.approve(p, owner)
    applied = p.operations[0]
    store = get_record_store(workspace)
    store.create(applied["table_id"], {applied["new_ids"][NOTES]: "DHL"}, actor=owner)
    assert "1 records have been added to Couriers since." in engine.blockers(p)
    with pytest.raises(ChangeError):
        engine.undo(p, owner)


def test_a_later_structure_change_blocks_undo(workspace, owner, sale):
    sale("x")
    first = propose(workspace, {"op": "rename", "table": SALES, "field": NOTES, "label": "Remarks"})
    engine.approve(first, owner)
    second = propose(workspace, {"op": "rename", "table": SALES, "label": "Orders"})
    engine.approve(second, owner)
    assert engine.blockers(first) == [
        "The structure has changed since. Undo the later changes first, newest first."
    ]
    engine.undo(second, owner)
    engine.undo(first, owner)
    assert table(workspace, SALES).label == "Sales"


def test_restructuring_goes_alone(workspace, store):
    with pytest.raises(ChangeError, match="made on its own"):
        engine.propose(
            workspace,
            kind="structure",
            title="Two",
            operations=[
                {"op": "rename", "table": SALES, "label": "Orders"},
                {
                    "op": "add_choice",
                    "table": SALES,
                    "field": "fld_sale_payment_method",
                    "label": "POS",
                },
            ],
        )


def test_the_api_proposes_a_restructuring(client, workspace, owner, sale):
    sale("x")
    client.force_login(owner)
    url = reverse("changes", args=[workspace.id])
    op = {"op": "retire_field", "table": SALES, "field": NOTES}
    res = client.post(url, {"operation": op}, content_type="application/json")
    assert res.status_code == 201, res.content
    assert res.json()["title"] == "Retire Notes from Sales"
    assert ChangeProposal.objects.get(id=res.json()["id"]).source == "manual"

    refused = client.post(
        url,
        {"operation": {"op": "retire_field", "table": CUSTOMERS, "field": "fld_customer_name"}},
        content_type="application/json",
    )
    assert refused.status_code == 400
    assert "names each customer" in refused.json()["message"]
    other = client.post(
        url,
        {"operation": {"op": "add_choice", "table": SALES, "field": NOTES, "label": "x"}},
        content_type="application/json",
    )
    assert other.status_code == 400


def test_a_field_the_same_on_every_sale_of_a_customer_is_suggested_to_move(
    workspace, owner, sale, make_customer
):
    from apps.changes import arrange

    customers = [make_customer(fld_customer_name=f"C{i}") for i in range(4)]
    areas = ["Gate A", "Gate B", "Gate C", "Gate D"]
    for c, area in zip(customers, areas, strict=True):
        for _ in range(3):
            sale(area, customer=c)
    ideas = [i for i in arrange.ideas(workspace) if i["source"] == "detector:move"]
    assert len(ideas) == 1
    assert ideas[0]["title"] == "Move Notes from Sales to Customers"
    assert ideas[0]["evidence"] == [
        "Notes is the same on every Sales record of the same customer (4 customers, 12 records)."
    ]
    made = arrange.suggest(workspace)
    moved = next(p for p in made if p.source == "detector:move")
    engine.approve(moved, owner)
    assert "Notes" in labels(workspace, CUSTOMERS)


def test_no_move_is_suggested_when_one_customer_differs(workspace, sale, make_customer):
    from apps.changes import arrange

    customers = [make_customer(fld_customer_name=f"C{i}") for i in range(4)]
    for i, c in enumerate(customers):
        for j in range(3):
            sale(f"Gate {i}" if (i, j) != (0, 2) else "Gate 9", customer=c)
    assert not [i for i in arrange.ideas(workspace) if i["source"] == "detector:move"]
