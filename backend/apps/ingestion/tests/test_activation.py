"""Activation: publish the reviewed design and import the records (Phase 5, step 1)."""

from decimal import Decimal

import pytest
from django.db import connection

from apps.ingestion import activation
from apps.ingestion.models import GenerationJob, ReviewItem
from apps.notifications.models import Notification
from apps.schema_registry.models import SchemaVersion
from apps.storage.errors import ImportValidationError
from apps.storage.models import BusinessRecord, RecordFlag, RecordOrigin, RecordRelationship
from apps.storage.store import get_record_store
from apps.tenancy.models import Membership, Workspace

from .test_api import case, generate, onboard

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def run_on_commit_now(monkeypatch):
    monkeypatch.setattr(
        "django.db.transaction.on_commit", lambda fn, using=None, robust=False: fn()
    )


@pytest.fixture
def owner_client(make_user, client_for):
    user = make_user("nkechi", email="nkechi@example.com")
    return client_for(user), user


def activate(client, ws):
    return client.post(f"/api/workspaces/{ws}/activate/")


def latest_job(client, ws):
    return client.get(f"/api/workspaces/{ws}/generation-jobs/").data


def resolve_everything(client, ws):
    """Answer every open item with its first batch choice, as an owner might."""
    review = client.get(f"/api/workspaces/{ws}/review/").data
    decisions = []
    for group in review["groups"]:
        for item in group["items"]:
            if item["status"] != "open":
                continue
            choice = next(
                (
                    c
                    for c in (
                        "use_suggestion",
                        "keep",
                        "accept",
                        "day_first",
                        "empty",
                        "add_record",
                        "skip_row",
                    )
                    if c in item["choices"]
                ),
                item["choices"][0],
            )
            decisions.append({"item": item["id"], "choice": choice})
    response = client.post(
        f"/api/workspaces/{ws}/review-items/resolve/", {"decisions": decisions}, format="json"
    )
    assert response.status_code == 200, response.data
    return response.data


def money_total(ws, table_id, field_id):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT SUM((data ->> %s)::numeric) FROM business_records "
            "WHERE workspace_id = %s AND table_id = %s",
            [field_id, ws, table_id],
        )
        return cursor.fetchone()[0]


def test_activation_imports_everything_the_review_showed(owner_client):
    client, user = owner_client
    ws = onboard(client)
    generate(client, ws, case("01")["gold_proposal"])
    review = client.get(f"/api/workspaces/{ws}/review/").data
    assert review["can_activate"]

    response = activate(client, ws)
    assert response.status_code == 202, response.data
    job = latest_job(client, ws)
    assert job["activation_status"] == "done", job["activation_error"]
    assert job["activated_at"]

    # The design is published and the workspace is live.
    assert Workspace.objects.get(pk=ws).status == "active"
    assert SchemaVersion.objects.get(workspace_id=ws).status == "published"

    # Every table holds exactly the records the review promised, and the links are there.
    expected = {t["id"]: t["records"] for t in review["tables"]}
    assert job["activation_report"]["tables"] == expected
    for table_id, count in expected.items():
        assert BusinessRecord.objects.filter(workspace_id=ws, table_id=table_id).count() == count
    sales = next(t for t in review["tables"] if t["label"] == "Sales")
    assert (
        RecordRelationship.objects.filter(workspace_id=ws, from_table_id=sales["id"]).count()
        == 2 * sales["records"]
    )

    # The money total in the database is the one the review reconciled.
    total = next(r for r in review["reconciliation"] if r["kind"] == "total")
    assert money_total(ws, total["table_id"], total["field_id"]) == Decimal(total["imported"])

    # Provenance: each sale knows its row; each customer knows the rows its name was on.
    sale = BusinessRecord.objects.filter(workspace_id=ws, table_id=sales["id"]).first()
    origin = RecordOrigin.objects.get(record_id=sale.id)
    assert origin.source_file == "sales_jan.csv" and len(origin.source_rows) == 1
    detail = client.get(f"/api/workspaces/{ws}/tables/{sales['id']}/records/{sale.id}/").data
    assert detail["origin"]["source_file"] == "sales_jan.csv"
    assert detail["needs_check"] is False and detail["flags"] == []

    # Starter reports from the structure are ready on day one.
    from apps.reports.models import Report

    assert set(Report.objects.filter(workspace_id=ws).values_list("starter_key", flat=True)) == {
        "sales_summary",
        "top_products",
        "who_owes_you",
    }

    # The owner is told, and the review can no longer change.
    assert Notification.objects.filter(user=user, kind="workspace_active").exists()
    assert client.get(f"/api/workspaces/{ws}/review/").data["can_activate"] is False
    frozen = client.post(
        f"/api/workspaces/{ws}/review/structure/",
        {"operations": [{"op": "rename_table", "table_id": sales["id"], "label": "Orders"}]},
        format="json",
    )
    assert frozen.status_code == 400


def test_activating_twice_never_duplicates(owner_client):
    client, _ = owner_client
    ws = onboard(client)
    generate(client, ws, case("01")["gold_proposal"])
    assert activate(client, ws).status_code == 202
    count = BusinessRecord.objects.filter(workspace_id=ws).count()

    again = activate(client, ws)
    assert again.status_code == 400
    # A worker retry of the same job after it committed is a no-op too.
    job = GenerationJob.objects.get(workspace_id=ws)
    job.activation_status = "running"
    job.save()
    assert activation.run_activation(job).activation_status == "done"
    assert BusinessRecord.objects.filter(workspace_id=ws).count() == count


def test_open_decisions_block_activation(owner_client):
    client, _ = owner_client
    ws = onboard(client, files=("04",))
    generate(client, ws, case("04")["gold_proposal"])
    response = activate(client, ws)
    assert response.status_code == 400
    assert "decision" in str(response.data)
    assert Workspace.objects.get(pk=ws).status == "setup"

    resolve_everything(client, ws)
    assert activate(client, ws).status_code == 202
    assert latest_job(client, ws)["activation_status"] == "done"


def test_only_owner_or_admin_activates(owner_client, make_user, client_for):
    client, _ = owner_client
    ws = onboard(client)
    generate(client, ws, case("01")["gold_proposal"])
    for role in ("editor", "viewer"):
        member = make_user(role)
        Membership.objects.create(user=member, workspace_id=ws, role=role)
        assert activate(client_for(member), ws).status_code == 403
    stranger = client_for(make_user("stranger"))
    assert activate(stranger, ws).status_code == 404

    admin = make_user("admin")
    Membership.objects.create(user=admin, workspace_id=ws, role="admin")
    assert activate(client_for(admin), ws).status_code == 202
    assert Workspace.objects.get(pk=ws).status == "active"


def test_a_failed_import_changes_nothing_and_can_be_retried(owner_client, monkeypatch):
    client, _ = owner_client
    ws = onboard(client)
    generate(client, ws, case("01")["gold_proposal"])

    def broken(self, batches, *, actor=None, **_options):
        raise ImportValidationError(
            {0: {"fld_x": ["This field is required."]}}, table_id=batches[0][0]
        )

    with monkeypatch.context() as patch:
        patch.setattr("apps.storage.store.JsonbRecordStore.import_tables", broken)
        assert activate(client, ws).status_code == 202
    job = latest_job(client, ws)
    assert job["activation_status"] == "failed"
    assert "nothing was imported" in job["activation_error"]
    assert "This field is required." in job["activation_error"]
    # All or nothing: no records, the design is still a draft, the workspace still in setup.
    assert not BusinessRecord.objects.filter(workspace_id=ws).exists()
    assert SchemaVersion.objects.get(workspace_id=ws).status == "draft"
    assert Workspace.objects.get(pk=ws).status == "setup"
    assert client.get(f"/api/workspaces/{ws}/review/").data["can_activate"] is True

    assert activate(client, ws).status_code == 202
    assert latest_job(client, ws)["activation_status"] == "done"


def test_a_total_that_doesnt_add_up_after_saving_rolls_back(owner_client, monkeypatch):
    client, _ = owner_client
    ws = onboard(client)
    generate(client, ws, case("01")["gold_proposal"])
    original = activation._import

    def tamper(job, workspace, result):
        for entry in result.reconciliation:
            if entry["kind"] == "total":
                entry["imported"] = "1.00"
        return original(job, workspace, result)

    monkeypatch.setattr(activation, "_import", tamper)
    activate(client, ws)
    job = latest_job(client, ws)
    assert job["activation_status"] == "failed"
    assert "nothing was saved" in job["activation_error"]
    assert not BusinessRecord.objects.filter(workspace_id=ws).exists()


def _leave_one_value_unreadable(client, ws, *, required: bool):
    """Resolve everything, but answer one unreadable amount with text that still doesn't
    read as an amount: the decision is recorded, yet the value stays unsettled."""
    generate(client, ws, case("03")["gold_proposal"])
    first = ReviewItem.objects.filter(workspace_id=ws, kind="unreadable_value").first()
    if required:
        response = client.post(
            f"/api/workspaces/{ws}/review/structure/",
            {"operations": [{"op": "set_required", "field_id": first.field_id, "required": True}]},
            format="json",
        )
        assert response.status_code == 200, response.data
    resolve_everything(client, ws)
    item = ReviewItem.objects.get(workspace_id=ws, fingerprint=first.fingerprint, current=True)
    assert ("empty" in item.choices) is not required
    item.resolution = {"choice": "value", "value": "about half"}
    item.save()
    return item


def test_unsettled_values_are_imported_as_needs_check(owner_client):
    client, _ = owner_client
    ws = onboard(client, files=("03",))
    item = _leave_one_value_unreadable(client, ws, required=False)
    activate(client, ws)
    job = latest_job(client, ws)
    assert job["activation_status"] == "done", job["activation_error"]
    assert job["activation_report"]["flagged"] == 1
    flag = RecordFlag.objects.get(workspace_id=ws)
    assert flag.table_id == item.table_id and flag.reasons
    url = f"/api/workspaces/{ws}/tables/{flag.table_id}/records/"
    flagged = client.get(url, {"needs_check": "true"}).data
    assert flagged["count"] == 1 and flagged["results"][0]["needs_check"] is True
    assert flagged["results"][0]["values"].get(item.field_id) is None
    summary = {t["table_id"]: t for t in client.get(f"/api/workspaces/{ws}/tables/").data}
    assert summary[flag.table_id]["needs_check_count"] == 1

    # The record page shows why, and Mark as checked closes the flag.
    record_id = flagged["results"][0]["id"]
    detail = client.get(f"{url}{record_id}/").data
    assert detail["flags"][0]["reasons"] == flag.reasons
    assert detail["origin"]["source_rows"] == [item.source_row]
    checked = client.post(f"{url}{record_id}/check/")
    assert checked.status_code == 200 and checked.data["needs_check"] is False
    assert client.get(url, {"needs_check": "true"}).data["count"] == 0


def test_a_required_value_that_cant_be_read_stops_activation(owner_client):
    client, _ = owner_client
    ws = onboard(client, files=("03",))
    _leave_one_value_unreadable(client, ws, required=True)
    activate(client, ws)
    job = latest_job(client, ws)
    assert job["activation_status"] == "failed"
    assert "couldn't be saved, so nothing was imported" in job["activation_error"]
    assert "This field is required." in job["activation_error"]
    assert not BusinessRecord.objects.filter(workspace_id=ws).exists()


def _unique_date_build(client):
    """Case 01 with Sales' Date marked unique: the file repeats dates (13/01/2024 twice).

    The builder normally refuses a unique mark on a column that repeats, and on any date; both
    are switched off here so the review's own safety net is what's tested."""
    import copy
    from unittest import mock

    ws = onboard(client)
    proposal = copy.deepcopy(case("01")["gold_proposal"])
    sales = next(t for t in proposal["tables"] if t["label"] == "Sales")
    next(f for f in sales["fields"] if f["label"] == "Date")["unique"] = True
    with (
        mock.patch(
            "apps.ingestion.pipeline.column_repeats", return_value=(frozenset(), frozenset())
        ),
        mock.patch("apps.ai.proposal._NEVER_UNIQUE", frozenset()),
    ):
        generate(client, ws, proposal)
    review = client.get(f"/api/workspaces/{ws}/review/").data
    item = next(i for g in review["groups"] for i in g["items"] if i["kind"] == "unique_repeats")
    return ws, review, item


def decide(client, ws, item, choice):
    response = client.post(
        f"/api/workspaces/{ws}/review-items/resolve/",
        {"decisions": [{"item": item["id"], "choice": choice}]},
        format="json",
    )
    assert response.status_code == 200, response.data


def test_repeats_in_a_unique_field_are_the_owners_decision(owner_client):
    client, _user = owner_client
    ws, review, item = _unique_date_build(client)
    assert not review["can_activate"]  # must decide before activating
    # Nothing else in Sales is unique, so a record number is offered (ADR-30).
    assert item["choices"] == ["keep_first", "add_record_number", "allow_repeats"]
    assert "should be different for every sale" in item["message"]
    assert "(rows 2 and 3)" in item["message"]
    assert f"would leave out {item['payload']['repeats']} of your" in item["message"]


def test_keep_one_per_value_leaves_the_repeat_rows_out(owner_client):
    client, _user = owner_client
    ws, review, item = _unique_date_build(client)
    sales = next(t for t in review["tables"] if t["label"] == "Sales")
    decide(client, ws, item, "keep_first")
    assert activate(client, ws).status_code == 202
    job = latest_job(client, ws)
    assert job["activation_status"] == "done", job["activation_error"]
    saved = BusinessRecord.objects.filter(workspace_id=ws, table_id=sales["id"]).count()
    assert saved == sales["records"] - item["payload"]["repeats"]


def test_allow_repeats_keeps_every_row(owner_client):
    client, _user = owner_client
    ws, review, item = _unique_date_build(client)
    sales = next(t for t in review["tables"] if t["label"] == "Sales")
    decide(client, ws, item, "allow_repeats")
    assert activate(client, ws).status_code == 202
    job = latest_job(client, ws)
    assert job["activation_status"] == "done", job["activation_error"]
    saved = BusinessRecord.objects.filter(workspace_id=ws, table_id=sales["id"]).count()
    assert saved == sales["records"]


def test_a_refused_import_names_fields_not_ids():
    job = GenerationJob()
    exc = ImportValidationError(
        {3: {"fld_399ded307943": ["Same value as row 0."]}}, table_id="tbl_unknown"
    )
    message = activation._explain(exc, job)
    assert "fld_" not in message and "row 0" not in message
    assert message.startswith("1 record in a table couldn't be saved")


def test_a_record_number_keeps_every_row_and_numbers_them(owner_client):
    client, _user = owner_client
    ws, review, item = _unique_date_build(client)
    sales = next(t for t in review["tables"] if t["label"] == "Sales")
    decide(client, ws, item, "add_record_number")
    assert activate(client, ws).status_code == 202
    job = latest_job(client, ws)
    assert job["activation_status"] == "done", job["activation_error"]
    records = BusinessRecord.objects.filter(workspace_id=ws, table_id=sales["id"])
    assert records.count() == sales["records"]
    numbers = sorted(v for r in records for v in r.data.values() if str(v).startswith("SAL-"))
    assert numbers == [f"SAL-{i:03d}" for i in range(1, sales["records"] + 1)]


def test_a_question_found_at_activation_is_kept_for_the_review(owner_client):
    """A build made before a newer check: activation finds a new must-decide question. It is
    saved (not rolled back with the failed activation), so the review shows it and the next
    activation, once it is answered, goes through."""
    client, _user = owner_client
    ws, _review, item = _unique_date_build(client)
    ReviewItem.objects.filter(workspace_id=ws, kind="unique_repeats").delete()  # an older build
    assert client.get(f"/api/workspaces/{ws}/review/").data["can_activate"]
    activate(client, ws)
    job = latest_job(client, ws)
    assert job["activation_status"] == "failed"
    assert "1 new question came up in your review" in job["activation_error"]
    review = client.get(f"/api/workspaces/{ws}/review/").data
    assert not review["can_activate"]
    item = next(i for g in review["groups"] for i in g["items"] if i["kind"] == "unique_repeats")
    decide(client, ws, item, "allow_repeats")
    assert activate(client, ws).status_code == 202
    assert latest_job(client, ws)["activation_status"] == "done"


def test_an_order_with_many_items_activates_and_deletes_with_its_items(owner_client):
    """ADR-31 end to end: rows grouped by order number into orders, each with its items."""
    client, user = owner_client
    ws = onboard(client, files=("11",))
    generate(client, ws, case("11")["gold_proposal"])
    review = client.get(f"/api/workspaces/{ws}/review/").data
    assert review["can_activate"], [i["message"] for g in review["groups"] for i in g["items"]]
    assert activate(client, ws).status_code == 202
    assert latest_job(client, ws)["activation_status"] == "done"
    orders = next(t for t in review["tables"] if t["label"] == "Orders")
    items = next(t for t in review["tables"] if t["label"] == "Order items")
    assert BusinessRecord.objects.filter(workspace_id=ws, table_id=orders["id"]).count() == 3
    assert BusinessRecord.objects.filter(workspace_id=ws, table_id=items["id"]).count() == 6
    # ORD-503 holds three items; deleting it deletes them (they are its lines).
    store = get_record_store(Workspace.objects.get(pk=ws))
    order = next(
        r
        for r in BusinessRecord.objects.filter(workspace_id=ws, table_id=orders["id"])
        if "ORD-503" in r.data.values()
    )
    store.delete(orders["id"], order.id, expected_version=order.version, actor=user)
    assert BusinessRecord.objects.filter(workspace_id=ws, table_id=items["id"]).count() == 3


def test_a_formula_workbook_activates_with_worked_out_values(owner_client):
    """ADR-32 end to end: formula cells with no saved results become worked-out values."""
    client, user = owner_client
    ws = onboard(client, files=("12",))
    generate(client, ws, case("12")["gold_proposal"])
    review = client.get(f"/api/workspaces/{ws}/review/").data
    assert review["can_activate"], [i["message"] for g in review["groups"] for i in g["items"]]
    assert activate(client, ws).status_code == 202
    from apps.ingestion.models import GenerationJob

    job = GenerationJob.objects.filter(workspace_id=ws).latest("created_at")
    assert job.activation_status == "done", job.activation_error
    store = get_record_store(Workspace.objects.get(pk=ws))
    tables = {t.label: t for t in store.schema.ssd.tables}

    def by_title(label):
        table = tables[label]
        title = next(f for f in table.fields if f.display_role == "title")
        rows = store.hydrate(table.id, list(store.queryset(table.id)))
        return {r.values[title.id]: {f.label: r.values[f.id] for f in table.fields} for r in rows}

    sales = by_title("Sales")
    assert sales["RX-001"]["Unit price"] == "420.00"  # clinic: bulk price
    assert sales["RX-002"]["Unit price"] == "500.00"  # counter: retail price
    assert sales["RX-001"]["Net amount"] == "8400.00"
    assert sales["RX-001"]["Cost"] == "6000.00"
    assert sales["RX-001"]["Profit"] == "2400.00"
    products = by_title("Products")
    assert products["Amoxicillin 250mg"]["Units sold"] == 10  # the cancelled sale is left out
    customers = by_title("Customers")
    assert customers["Mercy Clinic"]["Total orders"] == 3
    assert customers["Mercy Clinic"]["Lifetime spend"] == "30400.00"
