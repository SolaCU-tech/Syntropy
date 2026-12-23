"""Hand-kept sheets: unlabelled total rows and separate lists kept beside the main table."""

from apps.ingestion.parsing import RawSheet
from apps.ingestion.profiling import profile_sheet, split_blocks, split_sheet, split_sheets


def _raw(rows, formulas=None, name="Sheet1"):
    return RawSheet(name=name, rows=[list(r) for r in rows], formulas=formulas or {})


def test_an_unlabelled_sum_row_is_a_total_not_a_record_or_a_column_formula():
    rows = [
        ["Name", "Qty"],
        ["Ada", "2"],
        ["Bayo", "3"],
        ["", "5"],  # =SUM(B2:B3)
        ["Chi", "4"],
        ["Dele", "1"],
        ["", "5"],  # =SUM(B5:B6): only the second batch
    ]
    sheet = split_sheet(_raw(rows, {1: [(3, "=SUM(B2:B3)"), (6, "=SUM(B5:B6)")]}))
    assert [r.number for r in sheet.rows] == [2, 3, 5, 6]
    assert [(r.number, r.covers) for r in sheet.totals_rows] == [(4, (2, 3)), (7, (5, 6))]
    assert sheet.formulas == {}


def test_a_file_saved_without_formulas_still_shows_its_total_rows():
    rows = [["Name", "Qty", "Price"], ["Ada", "2", "100"], ["Bayo", "3", "200"]]
    rows += [["Chi", "4", "300"], ["", "9", ""], ["Dele", "4", "50"]]
    sheet = split_sheet(_raw(rows))
    assert [r.number for r in sheet.totals_rows] == [5]
    assert [r.number for r in sheet.rows] == [2, 3, 4, 6]


def test_a_record_that_happens_to_equal_the_rows_above_is_kept():
    # Two rows only above it, and a name on it: never a total.
    rows = [["Name", "Qty"], ["Ada", "1"], ["Bayo", "1"], ["Chi", "2"], ["", "4"]]
    sheet = split_sheet(_raw(rows))
    assert [r.number for r in sheet.totals_rows] == [5]
    rows = [["Name", "Qty"], ["Ada", "1"], ["Bayo", "1"], ["Chi", "2"]]
    assert [r.number for r in split_sheet(_raw(rows)).rows] == [2, 3, 4]


def test_a_list_kept_beside_the_main_table_is_a_sheet_of_its_own():
    rows = [
        ["NAME", "QTY", "", "", ""],
        ["Ada", "2", "", "", ""],
        ["Bayo", "3", "", "joseph", "1"],
        ["Chi", "4", "", "dunsin", "jar"],
        ["Dele", "1", "", "", ""],
        ["Eko", "2", "", "", ""],
    ]
    main, side = split_sheets([_raw(rows)])
    assert main.name == "Sheet1"
    assert main.headers == ["NAME", "QTY"]
    assert len(main.rows) == 5
    assert side.name == "Sheet1 (columns D-E)"
    assert side.part_of == "Sheet1"
    assert side.headers == ["Column 4", "Column 5"]
    assert [(r.number, r.cells) for r in side.rows] == [
        (3, ["joseph", "1"]),
        (4, ["dunsin", "jar"]),
    ]
    assert set(side.letters) == {"D", "E"}
    assert profile_sheet(side)["part_of"] == "Sheet1"


def test_a_spacer_column_inside_one_table_keeps_it_whole():
    rows = [
        ["Name", "Qty", "", "Price"],
        ["Ada", "2", "", "100"],
        ["Bayo", "3", "", "200"],
        ["Chi", "4", "", "300"],
    ]
    assert len(split_blocks(_raw(rows))) == 1
    sheet = split_sheet(_raw(rows))
    assert sheet.headers == ["Name", "Qty", "Price"]


def test_a_side_list_with_its_own_header_row_uses_it():
    rows = [
        ["Name", "Qty", "", "", ""],
        ["Ada", "2", "", "Supplier", "Owed"],
        ["Bayo", "3", "", "Mama T", "500"],
        ["Chi", "4", "", "Iya B", "200"],
        ["Dele", "1", "", "", ""],
        ["Eko", "2", "", "", ""],
        ["Femi", "2", "", "", ""],
    ]
    _main, side = split_sheets([_raw(rows)])
    assert side.headers == ["Supplier", "Owed"]
    assert [r.number for r in side.rows] == [3, 4]


def _design(rows, formulas=None, **table):
    from apps.ai.proposal import Proposal, build_ssd
    from apps.ingestion.pipeline import SourceInput, _source_sheet

    sheet = split_sheet(_raw(rows, formulas))
    fields = [
        {"label": "Name", "kind": "text", "source_column": "Name", "role": "title"},
        {"label": "Amount", "kind": "money", "source_column": "Amount"},
    ]
    proposal = Proposal(
        tables=[
            {
                "label": "Sales",
                "source_file": "book.xlsx",
                "source_sheet": "Sheet1",
                "fields": fields,
                **table,
            }
        ]
    )
    built = build_ssd(proposal, [_source_sheet("book.xlsx", sheet)], currency="NGN")
    return built, [SourceInput("book.xlsx", [sheet])]


def _map(built, sources, decisions=None):
    from apps.ingestion.pipeline import map_and_collect

    _ssd, result = map_and_collect(built.document, built.plan, sources, decisions)
    return result


def test_a_subtotal_is_checked_against_the_rows_it_covers():
    rows = [["Name", "Amount"], ["Ada", "100"], ["Bayo", "200"], ["", "300"]]
    rows += [["Chi", "50"], ["Dele", "60"], ["", "100"]]  # wrong: 50 + 60 is 110
    built, sources = _design(rows, {1: [(3, "=SUM(B2:B3)"), (6, "=SUM(B5:B6)")]})
    result = _map(built, sources)
    mismatches = [i for i in result.items if i.kind == "reconciliation_mismatch"]
    assert [i.source_row for i in mismatches] == [7]
    assert "rows 5 to 6" in mismatches[0].message


def test_rows_the_design_set_aside_come_back_with_one_undo():
    rows = [["Name", "Amount"], ["Ada", "100"], ["Bayo", "200"], ["Chi", "300"]]
    rows += [["CARRIED FORWARD", ""], ["Dele", "60"]]
    built, sources = _design(rows, skip_rows=[5], skip_reason="a note, not a sale")
    result = _map(built, sources)
    table = built.document["tables"][0]["id"]
    assert result.counts()[table] == 4
    (item,) = [i for i in result.items if i.kind == "skipped_row"]
    assert item.source_row == 5 and "a note, not a sale" in item.message
    again = _map(built, sources, {item.fingerprint: {"choice": "undo"}})
    assert again.counts()[table] == 5


def test_counts_in_words_are_read_into_each_record_and_again_from_a_later_file():
    from apps.ai.proposal import Proposal, build_ssd
    from apps.ingestion.imports import _count_mappings, suggest_columns
    from apps.ingestion.pipeline import SourceInput, _source_sheet, map_and_collect

    rows = [["Name", "Qty", "Sizes"], ["Ada", "3", "2 large 1 small"]]
    rows += [["Bayo", "2", "1 large 1 small"], ["Chi", "4", "2 large 2 small"]]
    rows += [["Dele", "5", "all large"], ["Eko", "1", "gift, 2k deposit"], ["Femi", "2", ""]]
    sheet = split_sheet(_raw(rows))
    fields = [
        {"label": "Name", "kind": "text", "source_column": "Name", "role": "title"},
        {"label": "Qty", "kind": "integer", "source_column": "Qty", "role": "quantity"},
        {"label": "Notes", "kind": "text", "source_column": "Sizes"},
    ]
    table = {"label": "Orders", "source_file": "book.xlsx", "source_sheet": "Sheet1"}
    built = build_ssd(
        Proposal(tables=[{**table, "fields": fields}]),
        [_source_sheet("book.xlsx", sheet)],
        currency="NGN",
    )
    ssd, result = map_and_collect(built.document, built.plan, [SourceInput("book.xlsx", [sheet])])
    orders = ssd.tables[0]
    by_label = {f.label: f.id for f in orders.fields}
    got = [
        (r.values.get(by_label["Large"]), r.values.get(by_label["Small"]))
        for r in result.tables[orders.id].records.values()
    ]
    assert got == [(2, 1), (1, 1), (2, 2), (5, 0), (None, None), (None, None)]
    assert not [i for i in result.items if i.severity == "must_decide"]

    # A later file: the column still fills Notes, and its words are read again.
    columns = suggest_columns(ssd, orders, ["Name", "qty", "SIZES"])
    assert columns["SIZES"] == by_label["Notes"]
    later = split_sheet(_raw([["Name", "qty", "SIZES"], ["Gbenga", "2", "large"]]))
    again = _count_mappings(ssd, orders, later, columns)
    assert [(m.column, m.count.total_column) for m in again] == [("SIZES", "qty")] * 2
    assert not _count_mappings(ssd, orders, later, {**columns, "x": by_label["Large"]})[1:]
