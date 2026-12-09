"""Imports after activation: add a file, map it onto a table, decide, import (spec s.15)."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.audit.models import AuditEvent
from apps.ingestion.models import DataImport, SourceFile
from apps.notifications.models import Notification
from apps.storage.models import BusinessRecord, RecordOrigin
from apps.storage.testing import CUSTOMERS, SALES
from apps.tenancy.models import Workspace

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def run_on_commit_now(monkeypatch):
    monkeypatch.setattr(
        "django.db.transaction.on_commit", lambda fn, using=None, robust=False: fn()
    )


@pytest.fixture
def active(workspace, store):
    Workspace.objects.filter(pk=workspace.pk).update(status=Workspace.Status.ACTIVE)
    workspace.refresh_from_db()
    return workspace


@pytest.fixture
def api(active, owner, client_for):
    return client_for(owner)


def add_file(api, ws, name, text):
    return api.post(
        f"/api/workspaces/{ws.id}/imports/",
        {"file": SimpleUploadedFile(name, text.encode())},
        format="multipart",
    )


SALES_CSV = (
    "Date,Customer,Item,Qty,Unit price,Total,Paid,Status\n"
    "02/12/2026,Customer 1,Product 1,2,500,1000,1000,Paid\n"
    "03/12/2026,Mrs Bello,Product 1,1,500,500,0,Unpaid\n"
)


def test_add_a_sales_file_and_import_it(api, active, owner, make_customer, make_product):
    make_customer()  # "Customer 1"
    make_product()  # "Product 1"
    response = add_file(api, active, "december.csv", SALES_CSV)
    assert response.status_code == 201, response.data
    imp = response.data
    assert imp["status"] == "draft"
    assert imp["table_id"] == SALES  # guessed from the columns
    by_header = {c["header"]: c["field_id"] for c in imp["columns"]}
    assert by_header["Date"] == "fld_sale_date"
    assert by_header["Customer"] == "fld_sale_customer"
    assert by_header["Item"] == "fld_sale_product"
    url = f"/api/workspaces/{active.id}/imports/{imp['id']}/"

    # Fill the fields the names didn't match.
    columns = {
        **by_header,
        "Qty": "fld_sale_quantity",
        "Unit price": "fld_sale_unit_price",
        "Total": "fld_sale_total_amount",
        "Paid": "fld_sale_amount_paid",
        "Status": "fld_sale_payment_status",
    }
    response = api.patch(url, {"columns": columns}, format="json")
    assert response.status_code == 200, response.data
    imp = response.data
    assert imp["missing_required"] == []
    # "Mrs Bello" isn't a customer yet: one decision.
    orphan = [g for g in imp["groups"] if g["kind"] == "orphan_link"]
    assert orphan and orphan[0]["open"] == 1
    assert imp["can_run"] is False
    assert api.post(f"{url}run/").status_code == 400

    dates = next(g for g in imp["groups"] if g["kind"] == "ambiguous_date")
    response = api.post(
        f"{url}decisions/",
        {
            "decisions": [
                {"item": orphan[0]["items"][0]["id"], "choice": "add_record"},
                {"item": dates["items"][0]["id"], "choice": "day_first"},
            ]
        },
        format="json",
    )
    assert response.status_code == 200, response.data
    assert response.data["counts"]["open"] == 0, response.data["groups"]
    assert response.data["counts"]["new_linked"] == 1
    assert response.data["can_run"] is True

    response = api.post(f"{url}run/")
    assert response.status_code == 202, response.data
    imp = api.get(url).data
    assert imp["status"] == "done", imp["error"]
    assert imp["report"]["added"] == 2
    assert imp["report"]["new_linked"] == 1
    assert BusinessRecord.objects.filter(workspace=active, table_id=SALES).count() == 2
    dates = set(
        BusinessRecord.objects.filter(workspace=active, table_id=SALES).values_list(
            "data__fld_sale_date", flat=True
        )
    )
    assert dates == {"2026-12-02", "2026-12-03"}
    names = set(
        BusinessRecord.objects.filter(workspace=active, table_id=CUSTOMERS).values_list(
            "data__fld_customer_name", flat=True
        )
    )
    assert names == {"Customer 1", "Mrs Bello"}
    assert RecordOrigin.objects.filter(workspace=active, table_id=SALES).count() == 2
    assert AuditEvent.objects.filter(workspace=active, kind="import").count() == 1
    assert Notification.objects.filter(user=owner, kind="import_done").exists()

    listing = api.get(f"/api/workspaces/{active.id}/imports/").data
    assert [i["id"] for i in listing["imports"]] == [imp["id"]]
    assert listing["imports"][0]["table_label"] == "Sales"
    # A finished import stays in the history.
    assert api.delete(url).status_code == 400


def test_rows_already_there_are_left_out_unless_undone(api, active, make_customer):
    make_customer()  # Customer 1, phone 08030000001
    text = "Name,Phone,Area\nCustomer 1,08039999999,Yaba\nTunde,08031111111,Ikeja\n"
    imp = add_file(api, active, "customers.csv", text).data
    assert imp["table_id"] == CUSTOMERS
    assert imp["counts"]["duplicates"] == 1
    assert imp["counts"]["ready"] == 1
    dup = next(a for a in imp["assumptions"] if a["kind"] == "already_exists")
    url = f"/api/workspaces/{active.id}/imports/{imp['id']}/"

    undone = api.post(
        f"{url}decisions/", {"decisions": [{"item": dup["id"], "choice": "undo"}]}, format="json"
    ).data
    assert undone["counts"]["duplicates"] == 0 and undone["counts"]["ready"] == 2
    redone = api.post(
        f"{url}decisions/", {"decisions": [{"item": dup["id"], "choice": "reopen"}]}, format="json"
    ).data
    assert redone["counts"]["duplicates"] == 1

    api.post(f"{url}run/")
    done = api.get(url).data
    assert done["status"] == "done"
    assert done["report"]["added"] == 1 and done["report"]["duplicates"] == 1
    assert BusinessRecord.objects.filter(workspace=active, table_id=CUSTOMERS).count() == 2


def test_rows_the_store_refuses_are_listed_and_the_rest_go_in(api, active, make_customer):
    make_customer()  # phone 08030000001 is taken
    text = "Name,Phone\nAda,08030000001\nBisi,08032222222\n"
    imp = add_file(api, active, "more.csv", text).data
    url = f"/api/workspaces/{active.id}/imports/{imp['id']}/"
    api.post(f"{url}run/")
    done = api.get(url).data
    assert done["status"] == "done", done["error"]
    assert done["report"]["added"] == 1
    assert done["report"]["skipped"] == 1
    assert done["report"]["problems"][0]["row"] == 2
    assert "Phone" in done["report"]["problems"][0]["message"]


def test_missing_required_columns_block_the_import(api, active):
    imp = add_file(api, active, "sales.csv", "Date,Notes\n02/12/2026,hello\n").data
    url = f"/api/workspaces/{active.id}/imports/{imp['id']}/"
    imp = api.patch(url, {"table_id": SALES}, format="json").data
    assert "Product" in imp["missing_required"]
    assert imp["can_run"] is False
    response = api.post(f"{url}run/")
    assert response.status_code == 400


def test_changing_columns_is_checked(api, active):
    imp = add_file(api, active, "c.csv", "Name,Phone\nAda,0801\n").data
    url = f"/api/workspaces/{active.id}/imports/{imp['id']}/"
    both = {"Name": "fld_customer_name", "Phone": "fld_customer_name"}
    assert api.patch(url, {"columns": both}, format="json").status_code == 400
    unknown = {"Nope": "fld_customer_name"}
    assert api.patch(url, {"columns": unknown}, format="json").status_code == 400
    wrong_table = {"Name": "fld_sale_date"}
    assert api.patch(url, {"columns": wrong_table}, format="json").status_code == 400


def test_discarding_a_draft_removes_its_file(api, active):
    imp = add_file(api, active, "c.csv", "Name\nAda\n").data
    assert SourceFile.objects.filter(workspace=active, purpose="import").count() == 1
    url = f"/api/workspaces/{active.id}/imports/{imp['id']}/"
    assert api.delete(url).status_code == 204
    assert not DataImport.objects.filter(pk=imp["id"]).exists()
    assert not SourceFile.objects.filter(workspace=active, purpose="import").exists()


def test_import_files_dont_show_in_onboarding(api, active):
    add_file(api, active, "c.csv", "Name\nAda\n")
    assert api.get(f"/api/workspaces/{active.id}/source-files/").data == []


def test_only_owner_and_admin_import_and_only_with_a_structure(
    workspace, owner, add_member, client_for, published_ssd
):
    from apps.schema_registry import registry

    api = client_for(owner)
    response = add_file(api, workspace, "c.csv", "Name\nAda\n")
    assert response.status_code == 400  # nothing published yet
    registry.publish(registry.create_draft(workspace, published_ssd), published_by=owner)
    for role in ("editor", "viewer"):
        member = client_for(add_member(role))
        assert add_file(member, workspace, "c.csv", "Name\nAda\n").status_code == 403
        assert member.get(f"/api/workspaces/{workspace.id}/imports/").status_code == 403
    admin = client_for(add_member("admin"))
    assert add_file(admin, workspace, "c.csv", "Name\nAda\n").status_code == 201


def test_unreadable_file_is_a_failed_import(api, active):
    response = add_file(api, active, "bad.xlsx", "not a spreadsheet")
    assert response.status_code == 201
    assert response.data["status"] == "failed"
    assert response.data["error"]
