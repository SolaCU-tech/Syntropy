"""Every worked-out value reconciled against the owner's file before review (ADR-34)."""

from pathlib import Path

import pytest

from apps.ingestion.models import GenerationJob
from apps.storage.store import get_record_store
from apps.tenancy.models import Workspace

from .test_activation import activate, owner_client, run_on_commit_now  # noqa: F401
from .test_api import generate, upload

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parent / "data"


def _field(label, kind, column, **extra):
    return {
        "label": label,
        "kind": kind,
        "source_column": column,
        "required": False,
        "unique": False,
        "role": None,
        **extra,
    }


def _proposal(tables):
    return {
        "abstain": False,
        "business_summary": "A small shop.",
        "confidence": 0.95,
        "assumptions": [],
        "tables": tables,
    }


def _build(client, file, proposal):
    response = client.post(
        "/api/onboarding/",
        {"business_name": "Corner Shop", "business_type": "retail_shop", "size": "2_5"},
        format="json",
    )
    ws = response.data["workspace"]["id"]
    client.patch(
        f"/api/workspaces/{ws}/onboarding/",
        {"description": "A corner shop.", "step": "records", "consent": True},
        format="json",
    )
    assert upload(client, ws, file, (DATA / file).read_bytes()).status_code == 201
    assert generate(client, ws, proposal).status_code == 201
    return ws


def _items(client, ws):
    review = client.get(f"/api/workspaces/{ws}/review/").data
    must = [i for g in review["groups"] for i in g["items"]]
    return must + list(review["assumptions"]), review


def _decide(client, ws, item, choice):
    response = client.post(
        f"/api/workspaces/{ws}/review-items/resolve/",
        {"decisions": [{"item": item["id"], "choice": choice}]},
        format="json",
    )
    assert response.status_code == 200, response.data


def _values(ws, table_label, key_label, value_label):
    store = get_record_store(Workspace.objects.get(pk=ws))
    table = next(t for t in store.schema.ssd.tables if t.label == table_label)
    key = next(f for f in table.fields if f.label == key_label)
    value = next(f for f in table.fields if f.label == value_label)
    rows = store.hydrate(table.id, list(store.queryset(table.id)))
    return {r.values[key.id]: r.values.get(value.id) for r in rows}


STOCK = _proposal(
    [
        {
            "label": "Products",
            "source_file": "opening_stock.xlsx",
            "source_sheet": "Products",
            "one_record_per": "row",
            "fields": [
                _field("Code", "text", "Code", unique=True, required=True),
                _field("Product", "text", "Product", role="title", unique=True, required=True),
                _field("Opening stock", "integer", "Opening_Stock", role="quantity"),
                _field("Units sold", "integer", "Units_Sold"),
                _field("Stock on hand", "integer", "Stock_On_Hand"),
            ],
        },
        {
            "label": "Sales",
            "source_file": "opening_stock.xlsx",
            "source_sheet": "Sales",
            "one_record_per": "row",
            "fields": [
                _field("Sale ID", "text", "Sale_ID", role="title", unique=True, required=True),
                _field(
                    "Product",
                    "link",
                    "Code",
                    links_to="Products",
                    link_sentence="Each sale is of one product",
                ),
                _field("Qty", "integer", "Qty", role="quantity"),
            ],
        },
    ]
)

ON_HAND = {"Rice 5kg": 30, "Beans 2kg": 19, "Oil 1L": 29}  # opening - sold


def test_an_opening_stock_is_settled_without_a_question(owner_client):  # noqa: F811
    """In stock starts from the opening stock; the file's Stock on hand shows the sales in
    the file came after it. Code checks that reading on every product: an assumption."""
    client, _user = owner_client
    ws = _build(client, "opening_stock.xlsx", STOCK)
    items, review = _items(client, ws)
    kinds = {i["kind"] for i in items}
    assert "worked_out_mismatch" not in kinds, [i["message"] for i in items]
    settled = next(i for i in items if i["kind"] == "stock_counted_before")
    assert settled["severity"] == "assumed" and "all 3 products" in settled["message"]
    assert review["can_activate"]
    assert activate(client, ws).status_code == 202
    job = GenerationJob.objects.filter(workspace_id=ws).latest("created_at")
    assert job.activation_status == "done", job.activation_error
    assert _values(ws, "Products", "Product", "In stock") == ON_HAND


def test_undoing_the_opening_stock_asks_instead(owner_client):  # noqa: F811
    client, _user = owner_client
    ws = _build(client, "opening_stock.xlsx", STOCK)
    items, _review = _items(client, ws)
    settled = next(i for i in items if i["kind"] == "stock_counted_before")
    _decide(client, ws, settled, "undo")
    items, review = _items(client, ws)
    question = next(i for i in items if i["kind"] == "worked_out_mismatch")
    assert "In stock" in question["message"] and "3 of 3 products" in question["message"]
    assert "Stock on hand" in question["message"]
    assert not review["can_activate"]


STALE = _proposal(
    [
        {
            "label": "Sales",
            "source_file": "stale_total.xlsx",
            "source_sheet": "Sales",
            "one_record_per": "row",
            "fields": [
                _field("Sale ID", "text", "Sale_ID", role="title", unique=True, required=True),
                _field("Item", "text", "Item"),
                _field("Qty", "integer", "Qty", role="quantity"),
                _field("Price", "money", "Price", role="money"),
                _field("Line total", "money", "Line_Total", role="money"),
            ],
        }
    ]
)


def test_a_worked_out_value_the_file_disagrees_with_is_one_question(owner_client):  # noqa: F811
    client, _user = owner_client
    ws = _build(client, "stale_total.xlsx", STALE)
    items, review = _items(client, ws)
    questions = [i for i in items if i["kind"] == "worked_out_mismatch"]
    assert len(questions) == 1, [i["message"] for i in items]
    q = questions[0]
    assert "1 of 4 sales" in q["message"] and "S-001" in q["message"]
    assert "999" in q["message"] and "1,000" in q["message"]
    assert q["choices"] == ["use_worked_out", "keep_typed"]
    assert not review["can_activate"]

    # Keeping the file's numbers drops the rule: nothing left to disagree with.
    _decide(client, ws, q, "keep_typed")
    items, review = _items(client, ws)
    assert not [i for i in items if i["kind"] == "worked_out_mismatch" and i["status"] == "open"]
    assert review["can_activate"]
    assert activate(client, ws).status_code == 202
    assert _values(ws, "Sales", "Sale ID", "Line total")["S-001"] == "999.00"


def test_using_the_rule_replaces_the_files_number(owner_client):  # noqa: F811
    client, _user = owner_client
    ws = _build(client, "stale_total.xlsx", STALE)
    items, _review = _items(client, ws)
    q = next(i for i in items if i["kind"] == "worked_out_mismatch")
    _decide(client, ws, q, "use_worked_out")
    _items_after, review = _items(client, ws)
    assert review["can_activate"]
    assert activate(client, ws).status_code == 202
    assert _values(ws, "Sales", "Sale ID", "Line total")["S-001"] == "1000.00"
