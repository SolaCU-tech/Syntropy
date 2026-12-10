"""Worked-out fields (ADR-32): filled-in values, live formulas and totals across tables."""

import copy
from decimal import Decimal

import pytest

from apps.query.engine import run_query
from apps.schema_registry.ssd import SSDValidationError, parse_ssd
from apps.storage.errors import RecordValidationError
from apps.storage.filters import apply_filters, apply_ordering
from apps.storage.models import RecordFlag
from apps.storage.testing import CUSTOMERS, PAYMENTS, PRODUCTS, SALES, retail_with_policies
from apps.tenancy.models import Membership, Role

pytestmark = pytest.mark.django_db

WHOLESALE = "fld_product_wholesale_price"
UNITS_SOLD = "fld_product_units_sold"
REVENUE = "fld_product_revenue"
SPEND = "fld_customer_lifetime_spend"
ORDERS = "fld_customer_orders"
BASKET = "fld_customer_average_basket"
PRICE = "fld_sale_unit_price"
TOTAL = "fld_sale_total_amount"

PRICE_RULE = {
    "kind": "fill",
    "expr": {
        "if": [
            {
                "when": {
                    "left": {"field": "fld_sale_quantity"},
                    "is": "gte",
                    "right": {"number": "10"},
                },
                "then": {"field": WHOLESALE, "via": "fld_sale_product"},
            }
        ],
        "else": {"field": "fld_product_unit_price", "via": "fld_sale_product"},
    },
}


def money(fid, label, **extra):
    return {
        "id": fid,
        "key": fid.removeprefix("fld_"),
        "label": label,
        "type": "decimal",
        "precision": 14,
        "scale": 2,
        "currency": "NGN",
        "display_role": "money",
        **extra,
    }


def worked_out_doc():
    doc = retail_with_policies()
    tables = {t["id"]: t for t in doc["tables"]}
    tables[PRODUCTS]["fields"] += [
        money(WHOLESALE, "Wholesale price"),
        {
            "id": UNITS_SOLD,
            "key": "units_sold",
            "label": "Units sold",
            "type": "integer",
            "rule": {
                "kind": "total",
                "via": "fld_sale_product",
                "agg": "sum",
                "of": {"field": "fld_sale_quantity"},
                "where": {
                    "left": {"field": "fld_sale_payment_status"},
                    "is": "not_in",
                    "values": ["unpaid"],
                },
            },
        },
        money(
            REVENUE,
            "Revenue",
            rule={"kind": "total", "via": "fld_sale_product", "agg": "sum", "of": {"field": TOTAL}},
        ),
    ]
    tables[CUSTOMERS]["fields"] += [
        money(
            SPEND,
            "Lifetime spend",
            rule={
                "kind": "total",
                "via": "fld_sale_customer",
                "agg": "sum",
                "of": {"field": TOTAL},
            },
        ),
        {
            "id": ORDERS,
            "key": "orders",
            "label": "Orders",
            "type": "integer",
            "rule": {"kind": "total", "via": "fld_sale_customer", "agg": "count"},
        },
        money(
            BASKET,
            "Average basket",
            rule={
                "kind": "formula",
                "expr": {"op": "/", "args": [{"field": SPEND}, {"field": ORDERS}]},
            },
        ),
    ]
    for f in tables[SALES]["fields"]:
        if f["id"] == PRICE:
            f["rule"] = PRICE_RULE
            f["required"] = True
        if f["id"] == TOTAL:
            f["rule"] = {
                "kind": "formula",
                "expr": {"op": "*", "args": [{"field": "fld_sale_quantity"}, {"field": PRICE}]},
            }
            f["required"] = False
    return doc


@pytest.fixture
def published_ssd():
    return worked_out_doc()


@pytest.fixture
def product(make_product):
    return make_product(fld_product_unit_price="500.00", **{WHOLESALE: "450.00"})


def sale(store, owner, product, customer=None, quantity=2, actor=None, **values):
    base = {
        "fld_sale_date": "2026-12-10",
        "fld_sale_product": str(product.id),
        "fld_sale_quantity": quantity,
        "fld_sale_payment_status": "paid",
    }
    if customer is not None:
        base["fld_sale_customer"] = str(customer.id)
    return store.create(SALES, {**base, **values}, actor=actor or owner)


# --- The structure --------------------------------------------------------------------------


def _edit(path_table, field_id, **changes):
    doc = worked_out_doc()
    table = next(t for t in doc["tables"] if t["id"] == path_table)
    field = next(f for f in table["fields"] if f["id"] == field_id)
    field.update(changes)
    return doc


@pytest.mark.parametrize(
    ("table", "field", "changes"),
    [
        # A formula reading a field that isn't there.
        (SALES, TOTAL, {"rule": {"kind": "formula", "expr": {"field": "fld_nope_nope"}}}),
        # A link that isn't a link of this table.
        (
            SALES,
            TOTAL,
            {
                "rule": {
                    "kind": "formula",
                    "expr": {"field": "fld_product_name", "via": "fld_customer_name"},
                }
            },
        ),
        # A number field worked out as text.
        (SALES, TOTAL, {"rule": {"kind": "formula", "expr": {"field": "fld_sale_notes"}}}),
        # A total over a table that doesn't link here.
        (
            PRODUCTS,
            REVENUE,
            {
                "rule": {
                    "kind": "total",
                    "via": "fld_sale_customer",
                    "agg": "sum",
                    "of": {"field": TOTAL},
                }
            },
        ),
        # A filled-in value can't read a live one.
        (
            SALES,
            PRICE,
            {"rule": {"kind": "fill", "expr": {"field": REVENUE, "via": "fld_sale_product"}}},
        ),
        # Live values can't be required.
        (SALES, TOTAL, {"required": True}),
        # A count takes no "of".
        (
            CUSTOMERS,
            ORDERS,
            {
                "rule": {
                    "kind": "total",
                    "via": "fld_sale_customer",
                    "agg": "count",
                    "of": {"field": TOTAL},
                }
            },
        ),
        # Unknown operation.
        (
            SALES,
            TOTAL,
            {
                "rule": {
                    "kind": "formula",
                    "expr": {"op": "pow", "args": [{"number": "2"}, {"number": "3"}]},
                }
            },
        ),
    ],
)
def test_invalid_rules_are_refused(table, field, changes):
    with pytest.raises(SSDValidationError) as exc:
        parse_ssd(_edit(table, field, **changes))
    assert "ssd_invalid_rule" in exc.value.codes


def test_a_field_cannot_be_worked_out_from_itself():
    doc = worked_out_doc()
    customers = next(t for t in doc["tables"] if t["id"] == CUSTOMERS)
    spend = next(f for f in customers["fields"] if f["id"] == SPEND)
    spend["rule"] = {
        "kind": "formula",
        "expr": {"op": "*", "args": [{"field": BASKET}, {"field": ORDERS}]},
    }
    with pytest.raises(SSDValidationError) as exc:
        parse_ssd(doc)
    assert "ssd_invalid_rule" in exc.value.codes


def test_enum_results_must_be_options():
    doc = _edit(
        SALES,
        "fld_sale_payment_status",
        rule={
            "kind": "formula",
            "expr": {
                "if": [
                    {
                        "when": {
                            "left": {"field": "fld_sale_quantity"},
                            "is": "gt",
                            "right": {"number": "0"},
                        },
                        "then": {"text": "settled"},
                    }
                ],
                "else": {"text": "unpaid"},
            },
        },
    )
    with pytest.raises(SSDValidationError):
        parse_ssd(doc)


# --- Filled-in values -------------------------------------------------------------------------


def test_the_price_fills_in_from_the_product_by_quantity(store, owner, product):
    small = sale(store, owner, product, quantity=2)
    assert small.values[PRICE] == "500.00"
    assert small.values[TOTAL] == "1000.00"
    bulk = sale(store, owner, product, quantity=12)
    assert bulk.values[PRICE] == "450.00"
    assert bulk.values[TOTAL] == "5400.00"


def test_a_later_price_change_keeps_old_sales(store, owner, product):
    old = sale(store, owner, product)
    store.update(PRODUCTS, product.id, {"fld_product_unit_price": "600.00"}, expected_version=1)
    assert store.get(SALES, old.id).values[PRICE] == "500.00"
    assert sale(store, owner, product).values[PRICE] == "600.00"


def test_editing_what_it_reads_fills_it_in_again(store, owner, product, make_product):
    s = sale(store, owner, product, quantity=2)
    # Quantity goes past the threshold: the wholesale price applies.
    s = store.update(SALES, s.id, {"fld_sale_quantity": 10}, expected_version=s.version)
    assert s.values[PRICE] == "450.00"
    # Another product, with the form sending the old price untouched: it follows the product.
    other = make_product(fld_product_unit_price="900.00", **{WHOLESALE: "800.00"})
    s = store.update(
        SALES,
        s.id,
        {"fld_sale_product": str(other.id), "fld_sale_quantity": 1, PRICE: "450.00"},
        expected_version=s.version,
    )
    assert s.values[PRICE] == "900.00"


def test_editing_something_else_keeps_it(store, owner, product):
    s = sale(store, owner, product)
    store.update(PRODUCTS, product.id, {"fld_product_unit_price": "700.00"}, expected_version=1)
    s = store.update(SALES, s.id, {"fld_sale_notes": "gift"}, expected_version=s.version)
    assert s.values[PRICE] == "500.00"


def test_owners_can_change_it_and_it_is_marked(store, owner, product):
    s = sale(store, owner, product, **{PRICE: "300.00"})
    assert s.values[PRICE] == "300.00"
    flag = RecordFlag.objects.get(record_id=s.id, kind="changed_by_hand")
    assert "worked out as 500.00, entered 300.00" in flag.reasons[0]


def test_editors_can_change_it_within_the_limit(store, owner, workspace, product, make_user):
    editor = make_user("bisi")
    Membership.objects.create(workspace=workspace, user=editor, role=Role.EDITOR)
    s = sale(store, owner, product, actor=editor, **{PRICE: "460.00"})
    assert s.values[PRICE] == "460.00"
    with pytest.raises(RecordValidationError) as exc:
        sale(store, owner, product, actor=editor, **{PRICE: "300.00"})
    assert "up to 10%" in str(exc.value.details[PRICE])
    workspace.worked_out_change_limit = 50
    workspace.save()
    store.workspace.refresh_from_db()
    assert sale(store, owner, product, actor=editor, **{PRICE: "300.00"}).values[PRICE] == "300.00"


def test_a_required_filled_value_must_end_up_there(store, owner, make_product):
    no_wholesale = make_product(fld_product_unit_price="500.00")
    with pytest.raises(RecordValidationError) as exc:
        sale(store, owner, no_wholesale, quantity=20)
    assert PRICE in exc.value.details


def test_imports_keep_file_values_and_fill_blanks(store, owner, product):
    ids = store.import_records(
        SALES,
        [
            {
                "fld_sale_date": "2026-01-02",
                "fld_sale_product": str(product.id),
                "fld_sale_quantity": 1,
                PRICE: "480.00",
            },
            {
                "fld_sale_date": "2026-01-02",
                "fld_sale_product": str(product.id),
                "fld_sale_quantity": 1,
            },
        ],
        actor=owner,
    )
    assert [store.get(SALES, i).values[PRICE] for i in ids] == ["480.00", "500.00"]


# --- Live values ---------------------------------------------------------------------------------


def test_totals_follow_the_records(store, owner, product, make_customer):
    customer = make_customer()
    a = sale(store, owner, product, customer, quantity=2)
    sale(store, owner, product, customer, quantity=12)
    sale(store, owner, product, quantity=1, fld_sale_payment_status="unpaid")

    p = store.get(PRODUCTS, product.id).values
    assert p[UNITS_SOLD] == 14  # the unpaid sale is left out
    assert p[REVENUE] == "6900.00"
    c = store.get(CUSTOMERS, customer.id).values
    assert c[SPEND] == "6400.00"
    assert c[ORDERS] == 2
    assert c[BASKET] == "3200.00"

    store.delete(SALES, a.id)
    c = store.get(CUSTOMERS, customer.id).values
    assert (c[SPEND], c[ORDERS], c[BASKET]) == ("5400.00", 1, "5400.00")


def test_nothing_linked_gives_zero_and_no_division_error(store, make_customer):
    c = make_customer().values
    assert (c[SPEND], c[ORDERS], c[BASKET]) == ("0.00", 0, None)


def test_values_sent_for_live_fields_are_ignored(store, owner, product):
    s = sale(store, owner, product, **{TOTAL: "1.00"})
    assert s.values[TOTAL] == "1000.00"
    assert TOTAL not in store.queryset(SALES).get(id=s.id).data


def test_tables_filter_and_sort_by_worked_out_values(store, owner, make_product):
    cheap = make_product(fld_product_unit_price="100.00")
    dear = make_product(fld_product_unit_price="1000.00")
    for p in (cheap, dear):
        sale(store, owner, p, quantity=3)
    table = store.schema.table(PRODUCTS)
    qs = apply_filters(
        store.schema,
        table,
        store.queryset(PRODUCTS),
        [{"field": REVENUE, "op": "gt", "value": "1000"}],
    )
    assert [r.id for r in qs] == [dear.id]
    qs = apply_ordering(table, store.queryset(PRODUCTS), f"-{REVENUE}", store.schema)
    assert [r.id for r in qs][:2] == [dear.id, cheap.id]


def test_reports_add_up_worked_out_values(store, owner, workspace, product):
    sale(store, owner, product, quantity=2)
    sale(store, owner, product, quantity=12)
    result = run_query(
        workspace,
        {"table": SALES, "measures": [{"agg": "sum", "field": TOTAL}]},
    )
    assert Decimal(str(result.rows[0]["m0"])) == Decimal("6400.00")


def test_rules_read_in_plain_words():
    from apps.schema_registry.ssd import rules

    names = {
        "fld_sale_quantity": "Quantity",
        WHOLESALE: "Wholesale price",
        "fld_product_unit_price": "Retail price",
    }

    def name(ref):
        return f"{names[ref.field]} of the product" if ref.via else names[ref.field]

    text = rules.describe(copy.deepcopy(PRICE_RULE["expr"]), name)
    assert text == (
        "Wholesale price of the product when Quantity is at least 10; "
        "otherwise Retail price of the product"
    )


def test_the_form_preview_shows_worked_out_values(store, owner, workspace, product, client):
    client.force_login(owner)
    url = f"/api/workspaces/{workspace.id}/tables/{SALES}/records/preview/"
    body = {"values": {"fld_sale_product": str(product.id), "fld_sale_quantity": 12}}
    response = client.post(url, body, content_type="application/json")
    assert response.status_code == 200, response.content
    assert response.json()["values"] == {PRICE: "450.00", TOTAL: "5400.00"}
    # Half-typed values are fine: what doesn't read yet is left out of the working.
    body = {"values": {"fld_sale_product": str(product.id), "fld_sale_quantity": "1x"}}
    response = client.post(url, body, content_type="application/json")
    assert response.json()["values"] == {PRICE: "500.00", TOTAL: "0.00"}


def latest_doc():
    doc = worked_out_doc()
    customers = next(t for t in doc["tables"] if t["id"] == CUSTOMERS)
    customers["fields"] += [
        money(
            "fld_customer_last_price",
            "Last price paid",
            rule={
                "kind": "total",
                "via": "fld_sale_customer",
                "agg": "latest",
                "of": {"field": PRICE},
                "order_by": "fld_sale_date",
            },
        ),
        {
            "id": "fld_customer_last_status",
            "key": "last_status",
            "label": "Last payment",
            "type": "text",
            "rule": {
                "kind": "total",
                "via": "fld_sale_customer",
                "agg": "latest",
                "of": {"field": "fld_sale_payment_status"},
            },
        },
    ]
    return doc


@pytest.mark.parametrize("published_ssd", [latest_doc()])
def test_the_latest_linked_value(store, owner, product, make_customer):
    customer = make_customer()
    sale(store, owner, product, customer, quantity=12, fld_sale_date="2026-12-09")
    sale(
        store,
        owner,
        product,
        customer,
        quantity=1,
        fld_sale_date="2026-12-01",
        fld_sale_payment_status="unpaid",
    )
    c = store.get(CUSTOMERS, customer.id).values
    assert c["fld_customer_last_price"] == "450.00"  # the 9 December sale, by its date
    assert c["fld_customer_last_status"] == "unpaid"  # the sale added last


def test_a_latest_value_must_match_its_field():
    doc = _edit(
        CUSTOMERS,
        ORDERS,
        rule={
            "kind": "total",
            "via": "fld_sale_customer",
            "agg": "latest",
            "of": {"field": "fld_sale_payment_status"},
        },
    )
    with pytest.raises(SSDValidationError, match="same kind"):
        parse_ssd(doc)


# --- A link filled in from a link (a payment's customer, from its sale) ---------------------

PAYMENT_CUSTOMER = "fld_payment_customer"


def link_fill_doc(rule=None):
    doc = worked_out_doc()
    payments = next(t for t in doc["tables"] if t["id"] == PAYMENTS)
    payments["fields"].append(
        {
            "id": PAYMENT_CUSTOMER,
            "key": "customer",
            "label": "Customer",
            "type": "reference",
            "rule": rule
            or {"kind": "fill", "expr": {"field": "fld_sale_customer", "via": "fld_payment_sale"}},
        }
    )
    doc["relationships"].append(
        {
            "id": "rel_payment_customer",
            "from_table": PAYMENTS,
            "from_field": PAYMENT_CUSTOMER,
            "to_table": CUSTOMERS,
            "cardinality": "many_to_one",
            "optional": True,
            "on_delete": "set_null",
            "description": "Each payment is from one customer",
        }
    )
    return doc


def pay(store, owner, sale_record, **values):
    base = {"fld_payment_date": "2026-12-10", "fld_payment_amount": "100.00"}
    return store.create(
        PAYMENTS, {**base, "fld_payment_sale": str(sale_record.id), **values}, actor=owner
    )


@pytest.mark.parametrize("published_ssd", [link_fill_doc()])
def test_a_link_fills_in_from_the_linked_records_link(store, owner, product, make_customer):
    ada, bayo = make_customer(), make_customer()
    sold = sale(store, owner, product, ada)
    payment = pay(store, owner, sold)
    assert store.get(PAYMENTS, payment.id).values[PAYMENT_CUSTOMER] == str(ada.id)
    # One the person picks is kept.
    picked = pay(store, owner, sold, **{PAYMENT_CUSTOMER: str(bayo.id)})
    assert store.get(PAYMENTS, picked.id).values[PAYMENT_CUSTOMER] == str(bayo.id)
    # Moving the payment to another sale fills it in again from that sale.
    other = sale(store, owner, product, bayo)
    moved = store.update(
        PAYMENTS, payment.id, {"fld_payment_sale": str(other.id)}, expected_version=1
    )
    assert moved.values[PAYMENT_CUSTOMER] == str(bayo.id)


@pytest.mark.parametrize(
    "rule",
    [
        # Not through a link, or from a link to another table.
        {"kind": "fill", "expr": {"field": "fld_sale_customer"}},
        {"kind": "fill", "expr": {"field": "fld_sale_product", "via": "fld_payment_sale"}},
        {"kind": "formula", "expr": {"field": "fld_sale_customer", "via": "fld_payment_sale"}},
    ],
)
def test_a_link_fill_must_copy_the_same_kind_of_link(rule):
    with pytest.raises(SSDValidationError):
        parse_ssd(link_fill_doc(rule))
