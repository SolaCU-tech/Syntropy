"""A ledger photo added during setup, before there are tables, becomes a setup file."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.ai.providers import FakeProvider, override_provider
from apps.ingestion.models import SourceFile
from apps.ledgers.models import LedgerPage

from .test_reading import cell, photo

pytestmark = pytest.mark.django_db

COLUMNS = [
    {"heading": "Date", "field": "", "kind": "date"},
    {"heading": "Customer", "field": "", "kind": "text"},
    {"heading": "Amount", "field": "", "kind": "number"},
]


def reading(rows):
    return {
        "table": "",
        "columns": COLUMNS,
        "rows": [{"cells": r} for r in rows],
        "totals": [],
        "notes": "",
    }


ROWS = [
    [cell("2/12/26", "2026-12-02"), cell("Mama Tolu"), cell("45,000", "45000")],
    [cell("3/12/26", "2026-12-03"), cell("Bayo"), cell("12k", "1200")],  # misread: flagged
]


@pytest.fixture(autouse=True)
def run_on_commit_now(monkeypatch):
    monkeypatch.setattr(
        "django.db.transaction.on_commit", lambda fn, using=None, robust=False: fn()
    )


@pytest.fixture
def page(workspace, owner, client_for):
    fake = FakeProvider({"ledger_read": reading(ROWS), "ledger_check": reading(ROWS)})
    with override_provider(fake):
        response = client_for(owner).post(
            reverse("ledgers", kwargs={"workspace_id": workspace.id}),
            {"image": SimpleUploadedFile("sales.png", photo(), content_type="image/png")},
            format="multipart",
        )
    assert response.status_code == 201, response.data
    assert response.data["for_setup"] is True
    return LedgerPage.objects.get()


def url(page, suffix=""):
    return (
        reverse("ledger", kwargs={"workspace_id": page.workspace_id, "page_id": page.id}) + suffix
    )


def test_page_is_read_and_checked_with_the_kinds_the_reading_gave(page):
    assert page.status == "ready", page.error
    cols = page.reading["columns"]
    assert [c["kind"] for c in cols] == ["date", "text", "number"]
    assert page.reading["table"] is None
    amount = page.reading["rows"][1]["cells"]["c2"]
    assert amount["flags"], "12k read as 1200 must be flagged"
    assert page.reading["flagged"] == 1


def test_checked_page_becomes_a_setup_file(page, owner, client_for):
    client = client_for(owner)
    assert client.post(url(page, "import/")).status_code == 400  # a flagged cell is open

    # The kind survives an edit, so a number column still refuses words.
    bad = client.patch(
        url(page), {"cells": [{"row": 1, "column": "c2", "value": "twelve"}]}, format="json"
    )
    assert bad.status_code == 400
    fixed = client.patch(
        url(page), {"cells": [{"row": 1, "column": "c2", "value": "12000"}]}, format="json"
    )
    assert fixed.status_code == 200, fixed.data
    assert fixed.data["reading"]["flagged"] == 0

    # No tables to choose from yet.
    assert client.patch(url(page), {"table": "tbl_x"}, format="json").status_code == 400

    response = client.post(url(page, "import/"))
    assert response.status_code == 200, response.data
    page.refresh_from_db()
    assert page.status == "saved"
    source = page.source_file
    assert source.purpose == SourceFile.Purpose.ONBOARDING
    assert source.status == SourceFile.Status.READY
    sheet = source.profile[0]
    assert sheet["row_count"] == 2
    assert [c["name"] for c in sheet["columns"]] == ["Date", "Customer", "Amount"]

    # It is listed with the setup's other files, for the design to read.
    files = client.get(f"/api/workspaces/{page.workspace_id}/source-files/")
    assert files.status_code == 200, files.data
    assert [f["id"] for f in files.data] == [str(source.id)]
