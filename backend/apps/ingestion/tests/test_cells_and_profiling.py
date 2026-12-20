import io

import pytest
from openpyxl import Workbook

from apps.ingestion import cells
from apps.ingestion.cells import Certainty, DateOrder
from apps.ingestion.entities import duplicate_groups
from apps.ingestion.parsing import UnreadableFile, read_csv, read_file
from apps.ingestion.profiling import profile_sheet, split_sheet


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("₦1,200", "1200.00"),
        ("N1200", "1200.00"),
        ("NGN 500", "500.00"),
        ("₦ 3,500", "3500.00"),
        ("1,200.50", "1200.50"),
        ("(1,500)", "-1500.00"),
        ("2500", "2500.00"),
    ],
)
def test_money_that_is_certain(raw, value):
    parsed = cells.parse_number(raw, money=True, scale=2)
    assert parsed.certainty == Certainty.CERTAIN
    assert parsed.value == value


def test_money_shorthand_is_a_suggestion_not_a_fact():
    parsed = cells.parse_number("1.2k", money=True, scale=2)
    assert parsed.certainty == Certainty.SUGGESTED
    assert parsed.value == "1200.00"


@pytest.mark.parametrize("raw", ["paid half", "₦1.2k?", "about 500", "1,20,0"])
def test_money_that_cant_be_read(raw):
    assert cells.parse_number(raw, money=True, scale=2).certainty == Certainty.UNREADABLE


def test_extra_decimal_places_are_never_rounded_silently():
    parsed = cells.parse_number("1200.555", money=True, scale=2)
    assert parsed.certainty == Certainty.SUGGESTED


@pytest.mark.parametrize(
    ("raw", "scale", "money", "value"),
    [
        ("203519.99999999997", 2, True, "203520.00"),  # Material cost from a formula
        ("95121.9512195122", 2, True, "95121.95"),  # CPA = spend / orders
        ("0.013333333333333334", 4, False, "0.0133"),  # a defect rate
        ("0.02708695652173913", 4, False, "0.0271"),  # CTR
        ("4.421052631578948", 4, False, "4.4211"),  # ROAS
    ],
)
def test_a_formulas_floating_point_tail_is_rounded_without_asking(raw, scale, money, value):
    parsed = cells.parse_number(raw, money=money, scale=scale)
    assert (parsed.certainty, parsed.value) == (Certainty.CERTAIN, value)


def test_blank_cells():
    for raw in ["", "  ", "-", "N/A", None]:
        assert cells.parse_number(raw).certainty == Certainty.EMPTY


def test_dates_follow_the_columns_order():
    assert cells.parse_date("03/04/2024").value == "2024-04-03"
    assert cells.parse_date("03/04/2024", DateOrder.MONTH_FIRST).value == "2024-03-04"
    assert cells.parse_date("3rd Jan 2024").value == "2024-01-03"
    assert cells.parse_date("Jan 5, 24").value == "2024-01-05"
    assert cells.parse_date("2024-07-01").value == "2024-07-01"
    assert cells.parse_date("13/04/2024", DateOrder.MONTH_FIRST).certainty == Certainty.UNREADABLE


def test_date_convention_detection():
    assert cells.detect_date_convention(["13/01/2024", "02/03/2024"]).order == DateOrder.DAY_FIRST
    assert cells.detect_date_convention(["01/13/2024", "02/03/2024"]).order == DateOrder.MONTH_FIRST
    ambiguous = cells.detect_date_convention(["03/04/2024", "05/06/2024"])
    assert ambiguous.order is None and ambiguous.ambiguous
    assert ambiguous.examples[0] == "03/04/2024"
    conflicting = cells.detect_date_convention(["13/01/2024", "01/13/2024"])
    assert conflicting.conflicting


def test_booleans_and_formulas():
    assert cells.parse_boolean("Yes").value is True
    assert cells.parse_boolean("unpaid").value is False
    assert cells.parse_boolean("maybe").certainty == Certainty.UNREADABLE
    assert cells.looks_like_formula("=SUM(A1:A3)")
    assert cells.looks_like_formula("@cmd")
    assert not cells.looks_like_formula("-500")


def test_duplicate_names_are_grouped_for_the_owner():
    names = {
        "mr ade": "Mr Ade",
        "ade o": "Ade O.",
        "adebayo": "Adebayo",
        "chioma": "Chioma",
        "chiomma": "Chiomma",
        "ada": "Ada",
        "tunde": "Tunde",
    }
    assert duplicate_groups(names) == [["ade o", "adebayo", "mr ade"], ["chioma", "chiomma"]]


CSV = (
    b"Mama Nkechi Sales Jan 2024,,\n"
    b",,\n"
    b"Date,Customer,Amount\n"
    b'13/01/2024,Ade,"N1,200"\n'
    b",,\n"
    b"14/01/2024,Chioma,=1+1\n"
    b"Total,,1700\n"
)


def test_header_not_on_row_one_blank_and_totals_rows():
    sheet = split_sheet(read_csv(CSV, name="jan"))
    assert sheet.header_row == 3
    assert sheet.headers == ["Date", "Customer", "Amount"]
    assert [r.number for r in sheet.rows] == [4, 6]
    assert [r.number for r in sheet.totals_rows] == [7]
    assert sheet.blank_rows == 1
    profile = profile_sheet(sheet)
    codes = {p["code"] for p in profile["problems"]}
    assert {"header_not_first_row", "totals_rows"} <= codes
    amount = profile["columns"][2]
    assert amount["formula_like"] == 1
    assert profile["columns"][0]["date_order"] == "day_first"
    assert profile["columns"][1]["date_order"] is None
    assert len(profile["preview"]) == 2


def test_csv_encodings_and_delimiters():
    sheet = read_csv("Name;Price\nGarri;₦500\n".encode("cp1252", errors="replace"))
    assert sheet.rows[0] == ["Name", "Price"]
    with pytest.raises(UnreadableFile):
        read_csv(b"\x00\x01\x02binary")


def test_xlsx_dates_and_numbers_become_clean_text():
    wb = Workbook()
    ws = wb.active
    ws.title = "Sales"
    from datetime import datetime

    ws.append(["Date", "Qty", "Price"])
    ws.append([datetime(2024, 3, 2), 2, 1500.0])
    ws.append([datetime(2024, 3, 2, 14, 30), 1, 0.1])
    buffer = io.BytesIO()
    wb.save(buffer)
    sheets = read_file("sales.xlsx", buffer.getvalue())
    assert sheets[0].rows[1] == ["2024-03-02", "2", "1500"]
    assert sheets[0].rows[2] == ["2024-03-02T14:30:00", "1", "0.1"]


def test_unsupported_and_broken_files():
    with pytest.raises(UnreadableFile):
        read_file("notes.txt", b"hello")
    with pytest.raises(UnreadableFile):
        read_file("broken.xlsx", b"not a zip")


def test_a_percent_is_read_as_its_fraction():
    # "10%" is kept as 0.1, as a spreadsheet keeps it; an amount of money never is.
    assert cells.parse_number("10%", scale=2).value == "0.10"
    assert cells.parse_number("12.5%").value == "0.125"
    assert cells.parse_number("10%", money=True).certainty == Certainty.UNREADABLE
