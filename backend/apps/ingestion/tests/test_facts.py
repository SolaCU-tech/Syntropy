"""The fact sheet (ADR-34 phase 3): facts about every row, worked out by code."""

import json

from apps.golden.harness import case_slugs, load_case
from apps.ingestion import facts as fact_module
from apps.ingestion.facts import MAX_CHARS, fact_sheet
from apps.ingestion.parsing import read_csv, read_file
from apps.ingestion.profiling import split_sheets


def _sheet(name, text):
    return (f"{name}.csv", split_sheets([read_csv(text.encode(), name=name)])[0])


CLIENTS = _sheet(
    "Clients",
    "Client,Branch,Lifetime spend,Tier\n"
    "Dangote,Apapa,900000,Gold\n"
    "Dangote,Ikeja,900000,Gold\n"
    "Dangote,Kano,900000,Silver\n"
    "Zenith,VI,120000,Bronze\n"
    "Zenith,Lekki,120000,Bronze\n"
    "Olam,Ikeja,50000,Silver\n",
)
WAYBILLS = _sheet(
    "Waybills",
    "Waybill,Client,Amount,Status\n"
    + "".join(
        f"WB-{i:03d},{c},{a},{s}\n"
        for i, (c, a, s) in enumerate(
            [
                ("Dangote", 400000, "Delivered"),
                ("Zenith", 120000, "Delivered"),
                ("Dangote", 500000, "Delivered"),
                ("Olam", 50000, "Cancelled"),
                ("Unilever", 70000, "In transit"),
            ],
            1,
        )
    ),
)


def _column(facts, sheet, header):
    s = next(s for s in facts["sheets"] if s["sheet"] == sheet)
    return next((c for c in s["columns"] if c["header"] == header), {"header": header})


def test_uniqueness_and_every_value_come_from_every_row():
    facts = fact_sheet([CLIENTS, WAYBILLS])
    assert _column(facts, "Waybills", "Waybill")["unique"] is True
    client = _column(facts, "Clients", "Client")
    assert client["unique"] is False
    # Every value, with the most common first, even when samples would miss one.
    assert _column(facts, "Waybills", "Status")["all_values"] == [
        "Delivered",
        "Cancelled",
        "In transit",
    ]
    assert _column(facts, "Waybills", "Amount")["numbers"] == {"min": "50000", "max": "500000"}


def test_a_number_repeated_on_each_row_of_a_name_is_found():
    facts = fact_sheet([CLIENTS, WAYBILLS])
    clients = next(s for s in facts["sheets"] if s["sheet"] == "Clients")
    found = next(x for x in clients["same_within"] if x["name_column"] == "Client")
    assert "Lifetime spend" in found["same_on_every_row_of_a_name"]
    # Tier differs between Dangote's branches, so it isn't one value per name.
    assert "Tier" not in found["same_on_every_row_of_a_name"]
    assert found["names"] == 3 and found["rows"] == 6 and found["names_on_several_rows"] == 2


def test_matches_across_sheets_name_the_values_not_found():
    facts = fact_sheet([CLIENTS, WAYBILLS])
    match = next(
        m
        for m in facts["matches"]
        if m["values_of"] == "Waybills.Client" and m["found_in"] == "Clients.Client"
    )
    assert match["found"] == 3 and match["of"] == 4 and match["not_found"] == ["Unilever"]


def test_the_sheet_stays_small_without_losing_whole_columns(monkeypatch):
    monkeypatch.setattr(fact_module, "MAX_CHARS", 900)
    facts = fact_sheet([CLIENTS, WAYBILLS])
    assert _column(facts, "Waybills", "Waybill")["unique"] is True


def test_every_golden_workbook_fits_the_prompt_budget():
    for holdout in (False, True):
        for slug in case_slugs(holdout=holdout):
            case = load_case(slug, holdout=holdout)
            pairs = [
                (name, s)
                for name, data in case.file_bytes().items()
                for s in split_sheets(read_file(name, data))
            ]
            text = json.dumps(fact_sheet(pairs), ensure_ascii=False)
            assert len(text) <= MAX_CHARS, (slug, len(text))
