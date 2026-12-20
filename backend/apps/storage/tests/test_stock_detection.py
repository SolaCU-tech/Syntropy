"""Stock fixes found testing a real workbook (ADR-29 rule unchanged, ADR-32 additions).

The workbook had a products sheet with received and sold totals beside the stock number, a
separate inventory sheet holding each item's stock, deliveries with ordered and accepted
quantities, and sales with cancelled and returned ones. Nothing here names a business: the
shapes are general (a count, a record in between, a status that says "didn't happen").
"""

import pytest

from apps.schema_registry import registry
from apps.schema_registry.ssd import parse_ssd
from apps.schema_registry.stock import add_stock_tracking
from apps.storage.store import get_record_store

pytestmark = pytest.mark.django_db


def num(fid, label, kind="integer", **extra):
    field = {"id": fid, "key": fid.removeprefix("fld_"), "label": label, "type": kind, **extra}
    if kind == "decimal":
        field["scale"] = 2
    return field


def ref(fid, label):
    return {
        "id": fid,
        "key": fid.removeprefix("fld_"),
        "label": label,
        "type": "reference",
        "required": True,
    }


def title(fid, label):
    return {
        "id": fid,
        "key": fid.removeprefix("fld_"),
        "label": label,
        "type": "text",
        "display_role": "title",
    }


def link(rid, from_table, from_field, to_table):
    return {
        "id": rid,
        "from_table": from_table,
        "from_field": from_field,
        "to_table": to_table,
        "optional": False,
        "description": "link",
    }


def workbook_doc():
    return {
        "spec_version": "1.0",
        "tables": [
            {
                "id": "tbl_inventory",
                "key": "store_inventory",
                "label": "Store inventory",
                "fields": [
                    title("fld_inv_name", "Stock item name"),
                    num("fld_inv_qty_on_hand", "Qty on hand"),
                    num("fld_inv_reorder", "Reorder threshold"),
                ],
            },
            {
                "id": "tbl_products",
                "key": "products",
                "label": "Products",
                "fields": [
                    title("fld_prod_name", "Product name"),
                    ref("fld_prod_item", "Inventory source item"),
                    num("fld_prod_units_restocked", "Units restocked"),
                    num("fld_prod_units_sold", "Units sold"),
                    num("fld_prod_shelf_stock", "Current shelf stock"),
                ],
            },
            {
                "id": "tbl_restocks",
                "key": "stock_restocks",
                "label": "Stock restocks",
                "fields": [
                    ref("fld_rst_product", "Product"),
                    num("fld_rst_ordered", "Units ordered"),
                    num("fld_rst_accepted", "Units accepted"),
                ],
            },
            {
                "id": "tbl_sales",
                "key": "sales",
                "label": "Sales",
                "fields": [
                    ref("fld_sale_product", "Product"),
                    num("fld_sale_quantity", "Quantity", display_role="quantity"),
                    {
                        "id": "fld_sale_status",
                        "key": "order_status",
                        "label": "Order status",
                        "type": "enum",
                        "options": [
                            {"key": "completed", "label": "Completed"},
                            {"key": "cancelled", "label": "Cancelled"},
                            {"key": "returned", "label": "Returned"},
                        ],
                    },
                ],
            },
        ],
        "relationships": [
            link("rel_prod_item", "tbl_products", "fld_prod_item", "tbl_inventory"),
            link("rel_rst_product", "tbl_restocks", "fld_rst_product", "tbl_products"),
            link("rel_sale_product", "tbl_sales", "fld_sale_product", "tbl_products"),
        ],
    }


def test_the_count_is_the_stock_now_and_not_a_total():
    doc = workbook_doc()
    add_stock_tracking(doc)
    products = next(t for t in doc["tables"] if t["id"] == "tbl_products")
    worked = next(f for f in products["fields"] if f.get("balance"))
    # Units restocked comes first in the sheet, but it is a total of deliveries.
    assert worked["balance"]["start"] == "fld_prod_shelf_stock"


def test_deliveries_add_what_was_accepted_and_undone_sales_dont_count():
    doc = workbook_doc()
    add_stock_tracking(doc)
    products = next(t for t in doc["tables"] if t["id"] == "tbl_products")
    balance = next(f for f in products["fields"] if f.get("balance"))["balance"]
    assert balance["add"] == [{"via": "fld_rst_product", "amount": "fld_rst_accepted"}]
    assert balance["subtract"] == [
        {
            "via": "fld_sale_product",
            "amount": "fld_sale_quantity",
            "where": {
                "left": {"field": "fld_sale_status"},
                "is": "not_in",
                "values": ["cancelled", "returned"],
            },
        }
    ]
    parse_ssd(doc)


def test_stock_kept_on_a_separate_inventory_record_is_reached_through_the_product():
    doc = workbook_doc()
    # The products sheet's stock is worked out by its own rule (ADR-32), so the inventory
    # record holds the count.
    products = next(t for t in doc["tables"] if t["id"] == "tbl_products")
    for f in products["fields"]:
        if f["id"] in ("fld_prod_units_restocked", "fld_prod_units_sold"):
            f["rule"] = {
                "kind": "total",
                "via": "fld_sale_product",
                "agg": "sum",
                "of": {"field": "fld_sale_quantity"},
            }
        if f["id"] == "fld_prod_shelf_stock":
            f["rule"] = {
                "kind": "formula",
                "expr": {
                    "op": "-",
                    "args": [
                        {"field": "fld_prod_units_restocked"},
                        {"field": "fld_prod_units_sold"},
                    ],
                },
            }
    added = add_stock_tracking(doc)
    assert [a["table"] for a in added] == ["Store inventory"]
    inventory = next(t for t in doc["tables"] if t["id"] == "tbl_inventory")
    balance = next(f for f in inventory["fields"] if f.get("balance"))["balance"]
    assert balance["start"] == "fld_inv_qty_on_hand"
    assert balance["add"] == [
        {"via": "fld_rst_product", "amount": "fld_rst_accepted", "then": "fld_prod_item"}
    ]
    assert balance["subtract"][0]["then"] == "fld_prod_item"
    assert "leaving out cancelled and returned" in added[0]["message"]
    parse_ssd(doc)


def test_inventory_stock_moves_with_deliveries_and_sales(workspace, owner):
    doc = workbook_doc()
    products = next(t for t in doc["tables"] if t["id"] == "tbl_products")
    products["fields"] = [
        f for f in products["fields"] if f["id"] in ("fld_prod_name", "fld_prod_item")
    ]
    add_stock_tracking(doc)
    registry.publish(registry.create_draft(workspace, doc), published_by=owner)
    store = get_record_store(workspace)
    inventory = store.schema.table("tbl_inventory")
    in_stock = next(f.id for f in inventory.fields if f.balance is not None)

    item = store.create(
        "tbl_inventory", {"fld_inv_name": "Rice 50kg", "fld_inv_qty_on_hand": 18}, actor=owner
    )
    product = store.create(
        "tbl_products", {"fld_prod_name": "Rice", "fld_prod_item": str(item.id)}, actor=owner
    )

    def stock():
        return store.get("tbl_inventory", item.id).values[in_stock]

    assert stock() == 18
    store.create(
        "tbl_restocks",
        {"fld_rst_product": str(product.id), "fld_rst_ordered": 12, "fld_rst_accepted": 10},
        actor=owner,
    )
    assert stock() == 28
    store.create(
        "tbl_sales",
        {
            "fld_sale_product": str(product.id),
            "fld_sale_quantity": 3,
            "fld_sale_status": "completed",
        },
        actor=owner,
    )
    assert stock() == 25
    cancelled = store.create(
        "tbl_sales",
        {
            "fld_sale_product": str(product.id),
            "fld_sale_quantity": 5,
            "fld_sale_status": "cancelled",
        },
        actor=owner,
    )
    assert stock() == 25
    store.update("tbl_sales", cancelled.id, {"fld_sale_status": "completed"}, expected_version=1)
    assert stock() == 20
