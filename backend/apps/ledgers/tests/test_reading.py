"""Ledger pages: the AI reads, code checks every value and never invents one."""

import io
import json
from decimal import Decimal

import pytest
from django.urls import reverse
from PIL import Image, ImageDraw

from apps.ai.providers import FakeProvider, ImagePart, JsonRequest, ProviderError, override_provider
from apps.ledgers import evaluation
from apps.ledgers.models import LedgerPage
from apps.ledgers.reading import Cell, Col, Reading, build, check_cell, number_from
from apps.storage.testing import SALES
from apps.tenancy.models import Role

FIELDS = ["fld_sale_date", "fld_sale_total_amount", "fld_sale_payment_status"]


def photo(text="12/3  45,000  paid", size=(900, 1200)) -> bytes:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for y in range(100, size[1], 60):
        draw.line([(40, y), (size[0] - 40, y)], fill="#88a")
    draw.text((60, 120), text, fill="black")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def cell(text, value=None, sure=0.95, illegible=False):
    return {
        "text": text,
        "value": text if value is None else value,
        "sure": sure,
        "illegible": illegible,
        "box": [100, 50, 140, 300],
    }


def page_reading(rows, totals=(), table=SALES):
    return {
        "table": table,
        "columns": [
            {"heading": "Date", "field": FIELDS[0]},
            {"heading": "Amount", "field": FIELDS[1]},
            {"heading": "Paid?", "field": FIELDS[2]},
        ],
        "rows": [{"cells": r} for r in rows],
        "totals": list(totals),
        "notes": "",
    }


ROWS = [
    [cell("12/3/26", "2026-03-12"), cell("45,000", "45000"), cell("paid", "paid")],
    [cell("13/3", "2026-03-13"), cell("₦8,500/=", "8500"), cell("owing", "Owing")],
]
TOTAL = {
    "column": 1,
    "label": "Total",
    "text": "53,500",
    "value": "53500",
    "box": [900, 50, 940, 300],
}


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("45,000", Decimal(45000)),
        ("₦45,000.00", Decimal("45000.00")),
        ("45000/=", Decimal(45000)),
        ("45,000/-", Decimal(45000)),
        ("N 4,500", Decimal(4500)),
        ("4.5k", Decimal(4500)),
        ("4,50", None),
        ("forty", None),
        ("", None),
    ],
)
def test_numbers_are_read_from_what_was_written(text, number):
    assert number_from(text) == number


def number_col():
    return Col("c1", "Amount", None, "number")


def test_an_illegible_cell_has_no_value():
    got = check_cell(number_col(), Cell(**cell("4?,000", "45000", illegible=True)))
    assert got["value"] is None and got["flags"] == ["illegible"]


def test_an_unsure_cell_is_flagged():
    assert check_cell(number_col(), Cell(**cell("45,000", "45000", sure=0.5)))["flags"] == [
        "unsure"
    ]


def test_code_reads_the_number_itself_and_flags_a_disagreement():
    got = check_cell(number_col(), Cell(**cell("45,000", "4500")))
    assert got["value"] == "45000"
    assert got["flags"] == ["check"]


def test_a_date_whose_day_isnt_written_is_flagged_and_a_missing_year_is_said():
    col = Col("c0", "Date", None, "date")
    good = check_cell(col, Cell(**cell("12/3", "2026-03-12")))
    assert good["flags"] == [] and good["notes"] == ["No year is written; 2026 is assumed."]
    bad = check_cell(col, Cell(**cell("12/3", "2026-03-21")))
    assert bad["flags"] == ["check"]


def test_two_readings_that_agree_and_a_total_that_adds_up_flag_nothing(store):
    first = Reading.model_validate(page_reading(ROWS, [TOTAL]))
    page = build(first, first, store.schema.ssd, None)
    assert page["table"] == SALES
    assert page["flagged"] == 0
    assert [c["field"] for c in page["columns"]] == FIELDS
    owing = page["rows"][1]["cells"]["c2"]
    assert owing["value"] == "unpaid"  # the label "Owing" became its choice key
    assert page["totals"][0]["status"] == "matches"


def test_disagreements_missing_rows_and_wrong_totals_are_all_flagged(store):
    first = Reading.model_validate(page_reading(ROWS, [{**TOTAL, "text": "50,000"}]))
    second_rows = [[cell("12/3/26", "2026-03-12"), cell("46,000", "46000"), cell("paid", "paid")]]
    second = Reading.model_validate(page_reading(second_rows))
    page = build(first, second, store.schema.ssd, None)
    amount = page["rows"][0]["cells"]["c1"]
    assert "readings_differ" in amount["flags"] and amount["second"] == "46000"
    assert page["rows"][1]["flags"] == ["second_missed"]
    assert page["totals"][0]["status"] == "differs"
    assert all("total_differs" in r["cells"]["c1"]["flags"] for r in page["rows"])


def test_a_row_only_the_second_reading_saw_is_added_flagged(store):
    first = Reading.model_validate(page_reading(ROWS[1:]))
    second = Reading.model_validate(page_reading(ROWS))
    page = build(first, second, store.schema.ssd, None)
    assert [r["flags"] for r in page["rows"]] == [["only_second"], []]
    assert page["rows"][0]["cells"]["c1"]["value"] == "45000"


def test_the_photo_goes_to_gemini_inline():
    from apps.ai.providers.gemini import GeminiProvider

    body = GeminiProvider(api_key="k", model="m").build_body(
        JsonRequest("ledger_read", "s", "p", {}, images=(ImagePart("image/jpeg", b"abc"),))
    )
    parts = body["contents"][0]["parts"]
    assert parts[0] == {"inlineData": {"mimeType": "image/jpeg", "data": "YWJj"}}
    assert parts[1] == {"text": "p"}


def test_the_groq_test_provider_refuses_photos():
    from apps.ai.providers.groq import GroqProvider

    with pytest.raises(ProviderError):
        GroqProvider(api_key="k", model="m").generate_json(
            JsonRequest("ledger_read", "s", "p", {}, images=(ImagePart("image/jpeg", b"abc"),))
        )


# --- The API -----------------------------------------------------------------------------------


def ledgers_url(ws):
    return reverse("ledgers", kwargs={"workspace_id": ws.id})


def upload(client, ws, data=None, **extra):
    from django.core.files.uploadedfile import SimpleUploadedFile

    image = SimpleUploadedFile("page.png", data or photo(), content_type="image/png")
    return client.post(ledgers_url(ws), {"image": image, **extra}, format="multipart")


@pytest.mark.django_db
def test_a_page_is_read_twice_and_kept_with_its_photo(
    store, owner, client_for, django_capture_on_commit_callbacks
):
    fake = FakeProvider(
        {"ledger_read": page_reading(ROWS, [TOTAL]), "ledger_check": page_reading(ROWS)}
    )
    client = client_for(owner)
    with override_provider(fake), django_capture_on_commit_callbacks(execute=True):
        response = upload(client, store.workspace)
    assert response.status_code == 201, response.json()
    page = LedgerPage.objects.get()
    assert page.status == "ready" and page.reading["flagged"] == 0
    assert [r.purpose for r in fake.requests] == ["ledger_read", "ledger_check"]
    assert fake.requests[0].images[0].mime == "image/jpeg"
    second_prompt = json.loads(fake.requests[1].prompt)
    assert second_prompt["columns"] == ["Date", "Amount", "Paid?"]
    detail = client.get(
        reverse("ledger", kwargs={"workspace_id": store.workspace.id, "page_id": page.id})
    )
    assert detail.json()["reading"]["rows"][0]["cells"]["c1"]["value"] == "45000"
    image = client.get(
        reverse("ledger-image", kwargs={"workspace_id": store.workspace.id, "page_id": page.id})
    )
    assert image["Content-Type"] == "image/jpeg"
    assert Image.open(io.BytesIO(b"".join(image.streaming_content))).size == (900, 1200)
    # The same photo twice is refused.
    with override_provider(fake):
        assert upload(client, store.workspace).status_code == 400


@pytest.mark.django_db
def test_a_reading_that_fails_says_so(store, owner, client_for, django_capture_on_commit_callbacks):
    with (
        override_provider(FakeProvider({"ledger_read": ProviderError("quota")})),
        django_capture_on_commit_callbacks(execute=True),
    ):
        upload(client_for(owner), store.workspace)
    page = LedgerPage.objects.get()
    assert page.status == "failed" and "quota" in page.error


@pytest.mark.django_db
def test_not_a_photo_is_refused(store, owner, client_for):
    response = upload(client_for(owner), store.workspace, data=b"not an image")
    assert response.status_code == 400


@pytest.mark.django_db
def test_viewers_cant_add_pages_and_limited_editors_only_for_their_tables(
    store, client_for, add_member
):
    viewer = add_member(Role.VIEWER)
    assert upload(client_for(viewer), store.workspace).status_code == 403
    editor = add_member(Role.EDITOR, "ed")
    from apps.tenancy.models import Membership

    Membership.objects.filter(user=editor).update(table_access=["tbl_customers"])
    assert upload(client_for(editor), store.workspace, table=SALES).status_code == 400


# --- The evaluation -----------------------------------------------------------------------------


def test_the_evaluation_counts_right_caught_and_missed(tmp_path):
    (tmp_path / "p.csv").write_text(
        "Date:date,Amount:number\n2026-03-12,45000\n2026-03-13,8500\n2026-03-14,100\n"
    )
    expected = evaluation.load_expected(tmp_path / "p.csv")
    first = Reading.model_validate(
        {
            "table": "",
            "columns": [{"heading": "Date", "field": ""}, {"heading": "Amount", "field": ""}],
            "rows": [
                {"cells": [cell("12/3", "2026-03-12"), cell("45,000", "45000")]},
                {
                    "cells": [cell("13/3", "2026-03-13"), cell("8,600", "8600", sure=0.4)]
                },  # wrong, flagged
                {"cells": [cell("14/3", "2026-03-14"), cell("700", "700")]},  # wrong, not flagged
            ],
            "totals": [],
            "notes": "",
        }
    )
    reading = build(first, None, None, None, kinds=expected.kinds)
    s = evaluation.score_page("p", expected, reading)
    assert (s.cells, s.right, s.caught, s.missed) == (6, 4, 1, 1)
