"""Data-quality checks, the fixes they suggest, and merging records (with undo)."""

import pytest

from apps.changes import engine
from apps.changes.models import ChangeProposal
from apps.changes.quality import distance, norm, scan, suggest
from apps.storage.models import BusinessRecord, RecordRelationship
from apps.storage.store import get_record_store
from apps.storage.testing import CUSTOMERS, SALES

pytestmark = pytest.mark.django_db

NAME, PHONE, AREA = "fld_customer_name", "fld_customer_phone", "fld_customer_area"


def customer(store, name, phone=None, area="Yaba"):
    values = {NAME: name, AREA: area}
    if phone:
        values[PHONE] = phone
    return store.create(CUSTOMERS, values)


def sale(store, customer_id, product_id, day="2025-06-01"):
    return store.create(
        SALES,
        {
            "fld_sale_date": day,
            "fld_sale_customer": str(customer_id),
            "fld_sale_product": str(product_id),
            "fld_sale_quantity": 1,
            "fld_sale_unit_price": "1000.00",
            "fld_sale_total_amount": "1000.00",
            "fld_sale_amount_paid": "0.00",
            "fld_sale_payment_status": "unpaid",
        },
    )


@pytest.fixture
def shop(store, make_product):
    product = make_product()
    people = [customer(store, f"Customer number {i}", f"0803{i:07d}", "Yaba") for i in range(10)]
    for i in range(6):
        customer(store, f"Ikeja buyer {i}", f"0805{i:07d}", "Ikeja")
    customer(store, "Ikeja buyer 7", "08050000007", "ikeja")
    customer(store, "Ikeja buyer 8", "08050000008", " IKEJA")
    nkechi = customer(store, "Mama Nkechi", "08031111111", "Surulere")
    twin = customer(store, "mama  nkechi.", None, "Surulere")
    emeka = customer(store, "Chukwuemeka Obi", "08032222222", "Lekki")
    emka = customer(store, "Chukwuemka Obi", None, "Lekki")
    musa_a = customer(store, "Musa", "08033333333", "Yaba")
    musa_b = customer(store, "Musa", "08034444444", "Yaba")
    odd_phone = customer(store, "Odd phone", "+234-803", "Yaba")
    no_phone = customer(store, "No phone at all", None, "Yaba")
    sales = [sale(store, twin.id, product.id, f"2025-06-0{d}") for d in (1, 2)]
    sales.append(sale(store, nkechi.id, product.id))
    return locals()


def finding(result, kind, table=CUSTOMERS):
    found = next(t for t in result["tables"] if t["id"] == table)
    return [f for f in found["findings"] if f["kind"] == kind]


def test_helpers():
    assert norm("  Mama   Nkechi. ") == "mama nkechi"
    assert distance("chukwuemeka obi", "chukwuemka obi") == 1
    assert distance("ade", "ada") == 1
    assert distance("abc", "xyz", 1) > 1


def test_the_panel_reports_each_kind_of_problem(store, owner, workspace, shop):
    result = scan(workspace)
    dup = finding(result, "duplicates")[0]
    assert dup["count"] == 4  # two pairs
    assert dup["proposals"] == []  # nothing suggested yet
    repeated = finding(result, "repeated_names")[0]
    assert {r["id"] for r in repeated["records"]} == {
        str(shop["musa_a"].id),
        str(shop["musa_b"].id),
    }
    spellings = finding(result, "spellings")[0]
    assert spellings["field"] == "Area" and spellings["count"] == 2
    missing = finding(result, "missing")
    assert [m["field"] for m in missing] == ["Phone"]
    assert missing[0]["filter"] == {"all": [{"field": PHONE, "op": "is_empty"}]}
    odd = finding(result, "odd_values")
    assert [r["title"] for r in odd[0]["records"]] == ["Odd phone"]


def test_suggestions_are_made_once(store, owner, workspace, shop):
    made = suggest(workspace)
    titles = sorted(p.title for p in made)
    assert titles == [
        "Merge Chukwuemeka Obi and Chukwuemka Obi in Customers",
        "Merge Mama Nkechi and mama  nkechi. in Customers",
        "Use one spelling for each Area in Customers",
    ]
    assert suggest(workspace) == []
    # The panel now points at them.
    dup = finding(scan(workspace), "duplicates")[0]
    assert len(dup["proposals"]) == 2


def test_one_spelling_for_a_choice(store, owner, workspace, shop):
    proposal = next(p for p in suggest(workspace) if p.title.startswith("Use one spelling"))
    assert proposal.evidence == ["Ikeja is also written 'ikeja', ' IKEJA'."]
    engine.approve(proposal, owner)
    areas = {r.data[AREA] for r in BusinessRecord.objects.filter(table_id=CUSTOMERS)}
    assert "ikeja" not in areas and " IKEJA" not in areas


def test_merging_moves_links_fills_gaps_and_undoes(store, owner, workspace, shop):
    proposal = next(p for p in suggest(workspace) if "Mama Nkechi" in p.title)
    op = proposal.operations[0]
    nkechi, twin = str(shop["nkechi"].id), str(shop["twin"].id)
    # The one with more sales linked to it is kept.
    assert op["keep"] == twin and op["merge"] == [nkechi]
    assert op["values"] == {PHONE: "08031111111"}
    assert "1 linked records move to mama  nkechi.." in proposal.impact["lines"]

    engine.approve(proposal, owner)
    store = get_record_store(workspace)
    assert not BusinessRecord.objects.filter(id=nkechi).exists()
    assert store.get(CUSTOMERS, twin).values[PHONE] == "08031111111"
    linked = RecordRelationship.objects.filter(relationship_id="rel_sale_customer")
    assert {str(r.to_record_id) for r in linked} == {twin}

    engine.undo(proposal, owner)
    store = get_record_store(workspace)
    back = store.get(CUSTOMERS, nkechi)
    assert back.values[NAME] == "Mama Nkechi" and back.values[PHONE] == "08031111111"
    assert store.get(CUSTOMERS, twin).values.get(PHONE) is None
    moved_back = store.get(SALES, shop["sales"][2].id)
    assert moved_back.values["fld_sale_customer"] == nkechi
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.UNDONE


def test_api(store, owner, workspace, shop, client_for, add_member):
    client = client_for(owner)
    # Two merges and one spelling fix, plus making Area a list of choices (step 4).
    assert client.post(f"/api/workspaces/{workspace.id}/changes/scan/").data == {"created": 4}
    assert ChangeProposal.objects.filter(source="detector:choices").count() == 1
    panel = client.get(f"/api/workspaces/{workspace.id}/quality/").data
    assert {t["id"] for t in panel["tables"]} >= {CUSTOMERS, SALES}
    assert (
        client_for(add_member("editor")).get(f"/api/workspaces/{workspace.id}/quality/").status_code
        == 403
    )
