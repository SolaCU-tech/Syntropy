"""Photos added together: one photo review of only what was flagged, then pages with the
same columns go on as one setup file or one import (the data review)."""

import uuid

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.ai.providers import FakeProvider, override_provider
from apps.ingestion.models import DataImport, SourceFile
from apps.ledgers.models import LedgerPage
from apps.storage.testing import SALES
from apps.tenancy.models import Workspace

from .test_checking import HEADINGS, ROW_1, ROW_2
from .test_checking import reading as sales_reading
from .test_reading import cell, photo
from .test_setup import ROWS
from .test_setup import reading as setup_reading

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def run_on_commit_now(monkeypatch):
    monkeypatch.setattr(
        "django.db.transaction.on_commit", lambda fn, using=None, robust=False: fn()
    )


def add(client, ws, batch, readings):
    """Add one photo per reading, all in one batch."""
    for n, r in enumerate(readings):
        with override_provider(FakeProvider({"ledger_read": r, "ledger_check": r})):
            response = client.post(
                reverse("ledgers", kwargs={"workspace_id": ws.id}),
                {
                    "image": SimpleUploadedFile(
                        f"page{n + 1}.png", photo(f"page {n + 1}"), content_type="image/png"
                    ),
                    "batch": str(batch),
                },
                format="multipart",
            )
        assert response.status_code == 201, response.data


def url(ws, batch, suffix=""):
    return reverse("ledger-batch", kwargs={"workspace_id": ws.id, "batch": batch}) + suffix


CLEAN = [
    [cell("4/12/26", "2026-12-04"), cell("Ada"), cell("3,000", "3000")],
]


def test_setup_batch_shows_only_flags_then_becomes_one_file(workspace, owner, client_for):
    client = client_for(owner)
    batch = uuid.uuid4()
    add(client, workspace, batch, [setup_reading(ROWS), setup_reading(CLEAN)])
    summary = client.get(url(workspace, batch)).data
    assert summary["for_setup"] is True
    assert [p["flagged"] for p in summary["pages"]] == [1, 0]
    # Only the flagged cell is shown, not the clean page.
    assert len(summary["items"]) == 1
    item = summary["items"][0]
    assert (item["page_name"], item["row"], item["heading"]) == ("page1.png", 1, "Amount")
    assert item["text"] == "12k" and item["box"]
    assert summary["ready"] is False
    assert client.post(url(workspace, batch, "continue/")).status_code == 400

    fixed = client.patch(
        url(workspace, batch),
        {"cells": [{"page": item["page"], "row": 1, "column": "c2", "value": "12000"}]},
        format="json",
    )
    assert fixed.status_code == 200, fixed.data
    assert fixed.data["items"] == [] and fixed.data["ready"] is True

    done = client.post(url(workspace, batch, "continue/"))
    assert done.status_code == 200, done.data
    assert done.data["saved"] is True
    # Same columns: one file with every page's rows.
    assert len(done.data["source_files"]) == 1
    source = SourceFile.objects.get(pk=done.data["source_files"][0])
    assert source.purpose == SourceFile.Purpose.ONBOARDING
    assert source.profile[0]["row_count"] == 3
    assert "2 pages" in source.name
    assert set(LedgerPage.objects.values_list("status", flat=True)) == {"saved"}


@pytest.fixture
def active(store, make_customer, make_product):
    Workspace.objects.filter(pk=store.workspace.pk).update(status=Workspace.Status.ACTIVE)
    make_customer()
    make_product()
    return store.workspace


def test_batch_after_setup_becomes_one_import(active, owner, client_for):
    client = client_for(owner)
    batch = uuid.uuid4()
    add(client, active, batch, [sales_reading([ROW_1, ROW_2]), sales_reading([ROW_1])])
    summary = client.get(url(active, batch)).data
    assert summary["for_setup"] is False
    assert summary["table"] == SALES
    assert {c["field"] for c in summary["columns"]} == {f for _, f in HEADINGS}
    [item] = summary["items"]
    client.patch(
        url(active, batch),
        {"cells": [{"page": item["page"], "row": item["row"], "column": "c5", "value": "500"}]},
        format="json",
    )
    done = client.post(url(active, batch, "continue/"))
    assert done.status_code == 200, done.data
    [imp_id] = done.data["imports"]
    imp = DataImport.objects.get(pk=imp_id)
    assert imp.table_id == SALES
    assert imp.status == DataImport.Status.DRAFT  # the data review: the import screen


def test_rows_only_one_reading_saw_can_be_kept_or_removed(workspace, owner, client_for):
    client = client_for(owner)
    batch = uuid.uuid4()
    first = setup_reading(CLEAN + [[cell("5/12/26", "2026-12-05"), cell("Femi"), cell("700")]])
    second = setup_reading(CLEAN)
    with override_provider(FakeProvider({"ledger_read": first, "ledger_check": second})):
        client.post(
            reverse("ledgers", kwargs={"workspace_id": workspace.id}),
            {
                "image": SimpleUploadedFile("p.png", photo(), content_type="image/png"),
                "batch": str(batch),
            },
            format="multipart",
        )
    summary = client.get(url(workspace, batch)).data
    rows = [i for i in summary["items"] if i["column"] is None]
    assert len(rows) == 1 and rows[0]["cells"]["Customer"] == "Femi"
    kept = client.patch(
        url(workspace, batch),
        {"keep_rows": [{"page": rows[0]["page"], "row": rows[0]["row"]}]},
        format="json",
    )
    assert [i for i in kept.data["items"] if i["column"] is None] == []


def test_unknown_batch_is_not_found(workspace, owner, client_for):
    assert client_for(owner).get(url(workspace, uuid.uuid4())).status_code == 404
