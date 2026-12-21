"""Checking a ledger page and turning it into an import (Phase 7, step 4)."""

import pytest
from django.urls import reverse

from apps.ai.providers import FakeProvider, override_provider
from apps.ingestion.models import DataImport
from apps.ledgers.models import LedgerPage
from apps.storage.models import BusinessRecord
from apps.storage.testing import SALES
from apps.tenancy.models import Role, Workspace

from .test_reading import cell, photo

pytestmark = pytest.mark.django_db

HEADINGS = [
    ("Date", "fld_sale_date"),
    ("Name", "fld_sale_customer"),
    ("Item", "fld_sale_product"),
    ("Qty", "fld_sale_quantity"),
    ("Price", "fld_sale_unit_price"),
    ("Total", "fld_sale_total_amount"),
    ("Paid", "fld_sale_amount_paid"),
    ("Status", "fld_sale_payment_status"),
]


def reading(rows):
    return {
        "table": SALES,
        "columns": [{"heading": h, "field": f} for h, f in HEADINGS],
        "rows": [{"cells": r} for r in rows],
        "totals": [],
        "notes": "",
    }


ROW_1 = [
    cell("2/12/26", "2026-12-02"),
    cell("Customer 1", "Customer 1"),
    cell("Product 1", "Product 1"),
    cell("2"),
    cell("500"),
    cell("1,000", "1000"),
    cell("1000"),
    cell("paid", "paid"),
]
ROW_2 = [
    cell("3/12/26", "2026-12-03"),
    cell("Customer 1", "Customer 1"),
    cell("Product 1", "Product 1"),
    cell("1"),
    cell("500"),
    cell("5OO", "500", sure=0.5),  # unsure: must be checked
    cell("0"),
    cell("owing", "unpaid"),
]


@pytest.fixture(autouse=True)
def run_on_commit_now(monkeypatch):
    monkeypatch.setattr(
        "django.db.transaction.on_commit", lambda fn, using=None, robust=False: fn()
    )


@pytest.fixture
def page(store, owner, client_for, make_customer, make_product):
    Workspace.objects.filter(pk=store.workspace.pk).update(status=Workspace.Status.ACTIVE)
    make_customer()
    make_product()
    from django.core.files.uploadedfile import SimpleUploadedFile

    fake = FakeProvider(
        {"ledger_read": reading([ROW_1, ROW_2]), "ledger_check": reading([ROW_1, ROW_2])}
    )
    with override_provider(fake):
        response = client_for(owner).post(
            reverse("ledgers", kwargs={"workspace_id": store.workspace.id}),
            {"image": SimpleUploadedFile("page.png", photo(), content_type="image/png")},
            format="multipart",
        )
    assert response.status_code == 201, response.data
    return LedgerPage.objects.get()


def url(page, suffix=""):
    return (
        reverse("ledger", kwargs={"workspace_id": page.workspace_id, "page_id": page.id}) + suffix
    )


def test_flagged_cells_must_be_checked_before_importing(page, owner, client_for):
    client = client_for(owner)
    assert page.reading["flagged"] == 1
    blocked = client.post(url(page, "import/"))
    assert blocked.status_code == 400

    # A wrong value typed in is refused; the right one is kept and counts as checked.
    bad = client.patch(
        url(page), {"cells": [{"row": 1, "column": "c5", "value": "five hundred"}]}, format="json"
    )
    assert bad.status_code == 400
    fixed = client.patch(
        url(page), {"cells": [{"row": 1, "column": "c5", "value": "500"}]}, format="json"
    )
    assert fixed.status_code == 200
    assert fixed.data["reading"]["flagged"] == 0

    response = client.post(url(page, "import/"))
    assert response.status_code == 200, response.data
    page.refresh_from_db()
    assert page.status == "saved"
    imp = page.data_import
    assert imp.table_id == SALES
    assert set(imp.columns.values()) == {f for _, f in HEADINGS}

    run = client.post(f"/api/workspaces/{page.workspace_id}/imports/{imp.id}/run/")
    assert run.status_code == 202, run.data
    imp.refresh_from_db()
    assert imp.status == DataImport.Status.DONE, imp.error
    totals = sorted(
        BusinessRecord.objects.filter(table_id=SALES).values_list(
            "data__fld_sale_total_amount", flat=True
        )
    )
    assert totals == ["1000.00", "500.00"]
    statuses = set(
        BusinessRecord.objects.filter(table_id=SALES).values_list(
            "data__fld_sale_payment_status", flat=True
        )
    )
    assert statuses == {"paid", "unpaid"}


def test_rows_can_be_removed_and_added_and_columns_remapped(page, owner, client_for):
    client = client_for(owner)
    response = client.patch(url(page), {"remove_rows": [1], "add_row": True}, format="json")
    rows = response.data["reading"]["rows"]
    assert len(rows) == 2 and rows[1]["added"]
    response = client.patch(url(page), {"columns": {"c6": ""}}, format="json")
    assert response.data["reading"]["columns"][6]["field"] is None
    twice = client.patch(url(page), {"columns": {"c6": "fld_sale_date"}}, format="json")
    assert twice.status_code == 400


def test_editors_cant_use_ledgers(page, client_for, add_member):
    editor = add_member(Role.EDITOR)
    assert client_for(editor).get(url(page)).status_code == 403
