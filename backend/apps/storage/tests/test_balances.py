"""Worked-out stock (ADR-29): In stock = last stock count + received - sold since the count."""

import copy
from datetime import date

import pytest

from apps.query.engine import run_query
from apps.schema_registry import registry
from apps.schema_registry.ssd import SSDValidationError, parse_ssd
from apps.schema_registry.stock import add_stock_tracking, track_stock
from apps.storage.filters import apply_filters, apply_ordering
from apps.storage.models import BalanceAnchor
from apps.storage.store import get_record_store
from apps.storage.testing import PRODUCTS, SALES, product_values, retail_with_policies

COUNT = "fld_product_stock_quantity"
IN_STOCK = "fld_product_in_stock"

pytestmark = pytest.mark.django_db


def in_stock(store, product) -> int:
    return store.get(PRODUCTS, product.id).values[IN_STOCK]


def sell(make_sale, product, quantity):
    return make_sale(product=product, fld_sale_quantity=quantity)


# --- The structure --------------------------------------------------------------------------


def _with_field(**changes):
    doc = retail_with_policies()
    products = next(t for t in doc["tables"] if t["id"] == PRODUCTS)
    field = next(f for f in products["fields"] if f["id"] == IN_STOCK)
    field.update(changes)
    return doc


@pytest.mark.parametrize(
    "changes",
    [
        {"type": "text", "display_role": None},
        {"required": True},
        {"balance": {"start": "fld_product_unit_price_x", "subtract": []}},
        {"balance": {"start": COUNT, "subtract": []}},
        {
            "balance": {
                "start": "fld_product_name",
                "subtract": [{"via": "fld_sale_product", "amount": "fld_sale_quantity"}],
            }
        },
        {
            "balance": {
                "start": COUNT,
                "subtract": [{"via": "fld_sale_customer", "amount": "fld_sale_quantity"}],
            }
        },
        {
            "balance": {
                "start": COUNT,
                "subtract": [{"via": "fld_sale_product", "amount": "fld_sale_notes"}],
            }
        },
    ],
)
def test_invalid_worked_out_fields_are_refused(changes):
    with pytest.raises(SSDValidationError):
        parse_ssd(_with_field(**changes))


def test_a_worked_out_field_cannot_be_mapped_from_a_file():
    doc = retail_with_policies()
    doc["source_mappings"] = [
        {
            "id": "map_stock",
            "source_file": "stock.xlsx",
            "column": "In stock",
            "table": PRODUCTS,
            "field": IN_STOCK,
        }
    ]
    with pytest.raises(SSDValidationError) as exc:
        parse_ssd(doc)
    assert "ssd_invalid_balance" in exc.value.codes


# --- Records ---------------------------------------------------------------------------------


def test_sales_take_stock_away_and_put_it_back(store, make_product, make_sale):
    product = make_product(**{COUNT: 10})
    assert product.values[IN_STOCK] == 10
    sale = sell(make_sale, product, 3)
    assert in_stock(store, product) == 7

    store.update(SALES, sale.id, {"fld_sale_quantity": 4}, expected_version=1)
    assert in_stock(store, product) == 6

    store.delete(SALES, sale.id)
    assert in_stock(store, product) == 10


def test_a_new_count_starts_again(store, make_product, make_sale):
    product = make_product(**{COUNT: 10})
    sell(make_sale, product, 3)
    current = store.get(PRODUCTS, product.id)
    assert current.values[IN_STOCK] == 7

    # Counted the shelves: 9, not 7. Earlier sales no longer count.
    store.update(PRODUCTS, product.id, {COUNT: 9}, expected_version=current.version)
    assert in_stock(store, product) == 9
    sell(make_sale, product, 2)
    assert in_stock(store, product) == 7

    # Saving the count untouched (the form shows the worked-out number) changes nothing.
    current = store.get(PRODUCTS, product.id)
    store.update(PRODUCTS, product.id, {COUNT: 7}, expected_version=current.version)
    assert in_stock(store, product) == 7


def test_editing_other_fields_keeps_the_count(store, make_product, make_sale):
    product = make_product(**{COUNT: 10})
    sell(make_sale, product, 3)
    store.update(PRODUCTS, product.id, {"fld_product_unit_price": "99.00"}, expected_version=1)
    assert in_stock(store, product) == 7
    assert not BalanceAnchor.objects.filter(record_id=product.id).exists()


def test_a_value_sent_for_it_is_ignored(store, make_product):
    product = make_product(**{COUNT: 10, IN_STOCK: 500})
    assert product.values[IN_STOCK] == 10
    assert IN_STOCK not in store.queryset(PRODUCTS).get(id=product.id).data


def test_imported_counts_already_include_imported_sales(store, owner):
    product_id, sale_rows = None, []
    from uuid import uuid4

    product_id = uuid4()
    sale_rows = [
        {
            "fld_sale_date": "2026-11-01",
            "fld_sale_product": str(product_id),
            "fld_sale_quantity": 4,
            "fld_sale_unit_price": "100.00",
            "fld_sale_total_amount": "400.00",
        }
    ]
    store.import_tables(
        [
            (SALES, sale_rows, None),
            (PRODUCTS, [product_values(1) | {COUNT: 20}], [product_id]),
        ],
        actor=owner,
    )
    assert store.get(PRODUCTS, product_id).values[IN_STOCK] == 20
    store.import_records(SALES, [sale_rows[0] | {"fld_sale_quantity": 5}], actor=owner)
    assert store.get(PRODUCTS, product_id).values[IN_STOCK] == 15


def test_filters_and_sorting_use_the_worked_out_number(store, make_product, make_sale):
    a = make_product(**{COUNT: 10})
    b = make_product(**{COUNT: 4})
    sell(make_sale, a, 8)  # a: 2 left, b: 4 left
    table = store.schema.table(PRODUCTS)
    qs = apply_filters(
        store.schema,
        table,
        store.queryset(PRODUCTS),
        [{"field": IN_STOCK, "op": "lte", "value": 3}],
    )
    assert [r.id for r in qs] == [a.id]
    ordered = apply_ordering(table, store.queryset(PRODUCTS), IN_STOCK, store.schema)
    assert [r.id for r in ordered] == [a.id, b.id]
    assert (
        apply_filters(
            store.schema, table, store.queryset(PRODUCTS), [{"field": IN_STOCK, "op": "is_empty"}]
        ).count()
        == 0
    )


def test_reports_and_ask_read_it_like_any_number(store, make_product, make_sale):
    a = make_product(**{COUNT: 10})
    b = make_product(**{COUNT: 4})
    sell(make_sale, a, 8)
    sell(make_sale, b, 1)
    listing = run_query(
        store.workspace,
        {
            "table": PRODUCTS,
            "select": [{"field": "fld_product_name"}, {"field": IN_STOCK}],
            "where": {"all": [{"field": IN_STOCK, "op": "lt", "value": 5}]},
            "order_by": [{"by": "s1", "dir": "asc"}],
        },
        today=date(2026, 12, 9),
    )
    assert [r["s1"] for r in listing.rows] == [2, 3]
    total = run_query(
        store.workspace,
        {"table": PRODUCTS, "measures": [{"agg": "sum", "field": IN_STOCK}]},
        today=date(2026, 12, 9),
    )
    assert total.rows[0]["m0"] == 5
    # Through a link: each sale's product, and what's left of it.
    via = run_query(
        store.workspace,
        {
            "table": SALES,
            "select": [{"field": IN_STOCK, "via": ["fld_sale_product"]}],
            "order_by": [{"by": "s0", "dir": "asc"}],
        },
        today=date(2026, 12, 9),
    )
    assert [r["s0"] for r in via.rows] == [2, 3]


# --- Adding it to structures ---------------------------------------------------------------


def _without_in_stock() -> dict:
    doc = copy.deepcopy(retail_with_policies())
    products = next(t for t in doc["tables"] if t["id"] == PRODUCTS)
    products["fields"] = [f for f in products["fields"] if f["id"] != IN_STOCK]
    return doc


def test_add_stock_tracking_finds_count_and_sales():
    doc = _without_in_stock()
    added = add_stock_tracking(doc)
    assert len(added) == 1
    assert "minus quantity in Sales" in added[0]["message"]
    products = next(t for t in doc["tables"] if t["id"] == PRODUCTS)
    field = next(f for f in products["fields"] if f.get("balance"))
    assert field["label"] == "In stock"
    assert field["balance"]["subtract"] == [
        {"via": "fld_sale_product", "amount": "fld_sale_quantity"}
    ]
    parse_ssd(doc)
    assert add_stock_tracking(doc) == []  # already there


def test_deliveries_add_stock():
    doc = _without_in_stock()
    doc["tables"].append(
        {
            "id": "tbl_deliveries",
            "key": "stock_received",
            "label": "Stock received",
            "fields": [
                {
                    "id": "fld_delivery_product",
                    "key": "product",
                    "label": "Product",
                    "type": "reference",
                    "required": True,
                },
                {
                    "id": "fld_delivery_quantity",
                    "key": "quantity",
                    "label": "Quantity",
                    "type": "integer",
                    "display_role": "quantity",
                },
            ],
        }
    )
    doc["relationships"].append(
        {
            "id": "rel_delivery_product",
            "from_table": "tbl_deliveries",
            "from_field": "fld_delivery_product",
            "to_table": PRODUCTS,
            "optional": False,
            "description": "Each delivery is of one product",
        }
    )
    add_stock_tracking(doc)
    products = next(t for t in doc["tables"] if t["id"] == PRODUCTS)
    field = next(f for f in products["fields"] if f.get("balance"))
    assert field["balance"]["add"] == [
        {"via": "fld_delivery_product", "amount": "fld_delivery_quantity"}
    ]
    parse_ssd(doc)


def test_tables_without_stock_get_nothing():
    doc = _without_in_stock()
    products = next(t for t in doc["tables"] if t["id"] == PRODUCTS)
    products["fields"] = [f for f in products["fields"] if f["id"] != COUNT]
    assert add_stock_tracking(doc) == []


def test_existing_workspaces_keep_their_counts(workspace, owner):
    from apps.reports.models import Report
    from apps.reports.starters import create_starter_reports

    registry.publish(registry.create_draft(workspace, _without_in_stock()), published_by=owner)
    store = get_record_store(workspace)
    create_starter_reports(workspace, store.schema.ssd, version=store.schema.version.number)
    product = store.create(PRODUCTS, product_values(1) | {COUNT: 12}, actor=owner)
    store.create(
        SALES,
        {
            "fld_sale_date": "2026-11-01",
            "fld_sale_product": str(product.id),
            "fld_sale_quantity": 5,
            "fld_sale_unit_price": "100.00",
            "fld_sale_total_amount": "500.00",
        },
        actor=owner,
    )

    added = track_stock(workspace, user=owner)
    assert [a["field"] for a in added] == ["In stock"]
    store = get_record_store(workspace)
    field = next(f for _t, f in store.schema.ssd.balance_fields())
    # The count typed before the change is taken as today's count.
    assert store.get(PRODUCTS, product.id).values[field.id] == 12
    report = Report.objects.get(workspace=workspace, starter_key="stock_levels")
    assert report.query["select"][1]["field"] == field.id
    assert track_stock(workspace, user=owner) == []
