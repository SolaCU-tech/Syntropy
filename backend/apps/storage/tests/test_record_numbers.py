"""Record numbers the server gives (ADR-30): in order, never reused, never typed in."""

import pytest

from apps.schema_registry import registry
from apps.schema_registry.record_numbers import add_record_number, needs_record_number, prefix_for
from apps.schema_registry.ssd import SSDValidationError, parse_ssd
from apps.storage.errors import RecordValidationError
from apps.storage.store import get_record_store
from apps.storage.testing import PAYMENTS, SALES, retail_with_policies

pytestmark = pytest.mark.django_db


def _numbered_doc():
    doc = retail_with_policies()
    payments = next(t for t in doc["tables"] if t["id"] == PAYMENTS)
    assert needs_record_number(payments)
    field = add_record_number(doc, payments)
    return doc, field["id"]


@pytest.fixture
def numbered(store, workspace, owner):
    # After the plain retail schema (make_sale's), so this one is live.
    doc, field_id = _numbered_doc()
    registry.publish(registry.create_draft(workspace, doc), published_by=owner)
    return get_record_store(workspace), field_id


def _pay(store, owner, sale, **extra):
    return store.create(
        PAYMENTS,
        {
            "fld_payment_date": "2026-12-01",
            "fld_payment_amount": "100.00",
            "fld_payment_sale": str(sale.id),
            **extra,
        },
        actor=owner,
    )


def test_prefixes():
    assert prefix_for("Tailors", set()) == "TLR"
    assert prefix_for("Sales", set()) == "SAL"
    assert prefix_for("Orders", set()) == "ORD"
    assert prefix_for("Patients", set()) == "PTN"
    assert prefix_for("Payments", {"PYM"}) == "PYM2"


def test_numbers_count_up_and_are_never_reused(numbered, owner, make_sale):
    store, fid = numbered
    sale = make_sale()
    first = _pay(store, owner, sale, **{fid: "MINE-1"})  # a typed value is ignored
    second = _pay(store, owner, sale)
    assert (first.values[fid], second.values[fid]) == ("PYM-001", "PYM-002")
    store.delete(PAYMENTS, second.id, expected_version=second.version, actor=owner)
    assert _pay(store, owner, sale).values[fid] == "PYM-003"


def test_a_number_cant_be_edited(numbered, owner, make_sale):
    store, fid = numbered
    record = _pay(store, owner, make_sale())
    updated = store.update(
        PAYMENTS, record.id, {fid: "PYM-999"}, expected_version=record.version, actor=owner
    )
    assert updated.values[fid] == "PYM-001"


def test_an_import_numbers_rows_in_order_after_existing_records(numbered, owner, make_sale):
    store, fid = numbered
    sale = make_sale()
    _pay(store, owner, sale)
    rows = [
        {
            "fld_payment_date": "2026-12-02",
            "fld_payment_amount": "5.00",
            "fld_payment_sale": str(sale.id),
        }
        for _ in range(3)
    ]
    (ids,) = store.import_tables([(PAYMENTS, rows, None)], actor=owner)
    numbers = [store.get(PAYMENTS, i).values[fid] for i in ids]
    assert numbers == ["PYM-002", "PYM-003", "PYM-004"]


def test_a_failed_save_gives_its_number_back(numbered, owner, make_sale):
    store, fid = numbered
    sale = make_sale()
    with pytest.raises(RecordValidationError):
        _pay(store, owner, sale, fld_payment_amount="not money")
    assert _pay(store, owner, sale).values[fid] == "PYM-001"


@pytest.mark.parametrize("change", [{"unique": False}, {"required": True}, {"type": "integer"}])
def test_the_ssd_checks_a_record_number(change):
    doc, fid = _numbered_doc()
    field = next(f for t in doc["tables"] for f in t["fields"] if f["id"] == fid)
    field.update(change)
    with pytest.raises(SSDValidationError):
        parse_ssd(doc)


def test_no_number_for_a_table_with_its_own_unique_attribute():
    doc = retail_with_policies()
    sales = next(t for t in doc["tables"] if t["id"] == SALES)
    customers = next(t for t in doc["tables"] if any(f.get("unique") for f in t["fields"]))
    assert not needs_record_number(customers)
    assert needs_record_number(sales) == (not any(f.get("unique") for f in sales["fields"]))
