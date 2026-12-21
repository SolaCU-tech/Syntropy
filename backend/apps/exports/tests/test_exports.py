"""CSV exports of tables and reports, PDF reports, who may export, and the Activity line."""

import csv
import io
import json

import pytest

from apps.audit.models import AuditEvent
from apps.exports.cells import percent_text, safe_text
from apps.reports.tests.test_reports import starters
from apps.storage.testing import CUSTOMERS, SALES

pytestmark = pytest.mark.django_db


def table_url(workspace, table_id, query=""):
    return f"/api/workspaces/{workspace.id}/tables/{table_id}/export/{query}"


def report_url(workspace, report, kind, query=""):
    return f"/api/workspaces/{workspace.id}/reports/{report.id}/export/{kind}/{query}"


def read_csv(response) -> list[list[str]]:
    body = b"".join(response.streaming_content) if response.streaming else response.content
    text = body.decode("utf-8")
    assert text.startswith("\ufeff"), "Excel needs the byte order mark to read UTF-8"
    return list(csv.reader(io.StringIO(text[1:])))


def test_a_table_exports_with_names_labels_and_plain_numbers(
    store, owner, workspace, client_for, shop
):
    response = client_for(owner).get(table_url(workspace, SALES, "?ordering=fld_sale_date"))
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/csv")
    assert 'attachment; filename="sales-' in response["Content-Disposition"]
    rows = read_csv(response)
    header = rows[0]
    assert header[:4] == ["Date", "Customer", "Product", "Quantity"]
    first = dict(zip(header, rows[1], strict=True))
    assert first["Date"] == "2025-04-11"
    assert first["Customer"] == shop["customers"][2].values["fld_customer_name"]
    assert first["Product"] == shop["products"][2].values["fld_product_name"]
    assert first["Total"] == "800.00"
    assert first["Payment"] == "Paid"  # the choice's label, not its key
    assert len(rows) == 1 + 6

    event = AuditEvent.objects.get(workspace=workspace, kind="exported")
    assert event.summary == "Exported 6 Sales records to CSV"
    assert event.data == {"format": "csv", "rows": 6, "filtered": False}


def test_a_filtered_export_matches_the_table_screen(store, owner, workspace, client_for, shop):
    where = json.dumps({"all": [{"field": "fld_sale_payment_status", "op": "eq", "value": "paid"}]})
    client = client_for(owner)
    exported = read_csv(client.get(table_url(workspace, SALES), {"filter": where}))
    listed = client.get(
        f"/api/workspaces/{workspace.id}/tables/{SALES}/records/", {"filter": where}
    ).data
    assert len(exported) - 1 == listed["count"] == 3
    assert AuditEvent.objects.get(kind="exported").summary.endswith("(filtered)")


def test_only_owners_and_admins_export(store, workspace, client_for, add_member, shop):
    for role, allowed in [("admin", True), ("editor", False), ("viewer", False)]:
        client = client_for(add_member(role))
        status = 200 if allowed else 403
        assert client.get(table_url(workspace, CUSTOMERS)).status_code == status, role


def test_text_that_looks_like_a_formula_is_defused(store, owner, workspace, client_for):
    store.create(CUSTOMERS, {"fld_customer_name": "=HYPERLINK(1)", "fld_customer_phone": "1"})
    rows = read_csv(client_for(owner).get(table_url(workspace, CUSTOMERS)))
    assert rows[1][0] == "'=HYPERLINK(1)"
    assert safe_text("-5") == "'-5" and safe_text("Ade") == "Ade"
    assert percent_text("0.0133") == "1.33%"


def test_too_many_rows_are_refused_before_anything_is_written(
    store, owner, workspace, client_for, settings, shop
):
    settings.EXPORT_MAX_ROWS = 5
    response = client_for(owner).get(table_url(workspace, SALES))
    assert response.status_code == 400
    assert response.data["code"] == "too_many_rows"
    assert not AuditEvent.objects.filter(kind="exported").exists()


def test_a_report_exports_to_csv(store, owner, workspace, client_for, shop):
    report = starters(store, owner)["who_owes_you"]
    response = client_for(owner).get(report_url(workspace, report, "csv"))
    assert response.status_code == 200
    rows = read_csv(response)
    run = (
        client_for(owner)
        .post(f"/api/workspaces/{workspace.id}/reports/{report.id}/run/", {}, format="json")
        .data["result"]
    )
    assert rows[0] == [c["label"] for c in run["columns"]]
    assert len(rows) - 1 == len(run["rows"])
    # Customers show by name, amounts as plain numbers a spreadsheet can add up.
    names = {c.values["fld_customer_name"] for c in shop["customers"]}
    assert {r[0] for r in rows[1:]} <= names
    assert all("₦" not in cell and "," not in cell for r in rows[1:] for cell in r[1:])


def test_a_report_exports_to_pdf_with_its_period(store, owner, workspace, client_for, shop):
    report = starters(store, owner)["sales_summary"]
    response = client_for(owner).get(
        report_url(workspace, report, "pdf", "?period=custom&start=2025-06-01&end=2025-06-30")
    )
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert "2025-06-01-to-2025-06-30.pdf" in response["Content-Disposition"]
    event = AuditEvent.objects.get(kind="exported")
    assert event.summary == f"Exported the report {report.title} to PDF"


def test_every_starter_report_makes_a_pdf(store, owner, workspace, client_for, shop):
    client = client_for(owner)
    for report in starters(store, owner).values():
        response = client.get(report_url(workspace, report, "pdf"))
        assert response.status_code == 200, report.starter_key
        assert response.content.startswith(b"%PDF")


def test_an_empty_period_still_exports(store, owner, workspace, client_for, shop):
    report = starters(store, owner)["sales_summary"]
    query = "?period=custom&start=2020-01-01&end=2020-01-31"
    client = client_for(owner)
    assert client.get(report_url(workspace, report, "pdf", query)).status_code == 200
    assert len(read_csv(client.get(report_url(workspace, report, "csv", query)))) == 1


def test_report_exports_follow_report_rules(store, owner, workspace, client_for, add_member, shop):
    report = starters(store, owner)["sales_summary"]
    assert (
        client_for(add_member("editor")).get(report_url(workspace, report, "csv")).status_code
        == 403
    )
    assert client_for(owner).get(report_url(workspace, report, "xlsx")).status_code == 404
