"""The design's say on messy files, each checked by code against the file: code labels,
rows that aren't records, a sensible name for each record, and which starter reports fit."""

from apps.ai.proposal import Proposal, SourceSheet, build_ssd
from apps.reports.starters import plan_starters, stock_levels
from apps.schema_registry.ssd import parse_ssd

HEADERS = ["Name", "Qty", "Details", "Paid"]
ROWS = [
    ["Ada", "2", "ripe", "p"],
    ["Bayo", "3", "ripe", "p"],
    ["Chi", "4", "unripe", "un"],
    ["Dele", "1", "ripe", "P"],
    ["Eko", "2", "ripe", "p"],
    ["", "", "BATCH TWO", ""],
    ["Femi", "2", "unripe", "un"],
    ["Gbenga", "5", "ripe", "p"],
]
SHEET = SourceSheet(
    file="orders.xlsx",
    sheet="Sheet1",
    headers=HEADERS,
    rows=ROWS,
    row_numbers=list(range(2, 2 + len(ROWS))),
)


def _field(label, kind="text", **kw):
    return {"label": label, "kind": kind, "source_column": kw.pop("col", label), **kw}


def _orders(**extra):
    fields = extra.pop("fields", None) or [
        _field("Name"),
        _field("Qty", "integer", role="quantity"),
        _field("Details", role="title"),
        _field(
            "Paid",
            "enum",
            options=["p", "un"],
            option_labels=[
                {"value": "p", "label": "Paid"},
                {"value": "un", "label": "Unpaid"},
                {"value": "zz", "label": "Nothing"},
            ],
        ),
    ]
    return {
        "label": "Orders",
        "source_file": "orders.xlsx",
        "source_sheet": "Sheet1",
        "one_record_per": "row",
        "fields": fields,
        **extra,
    }


def _build(*tables):
    return build_ssd(Proposal(tables=list(tables)), [SHEET], currency="NGN")


def _table(built, label):
    return next(t for t in built.document["tables"] if t["label"] == label)


def _field_doc(table, label):
    return next(f for f in table["fields"] if f["label"] == label)


def test_codes_get_plain_labels_and_still_read_in():
    built = _build(_orders())
    paid = _field_doc(_table(built, "Orders"), "Paid")
    assert [(o["key"], o["label"]) for o in paid["options"]] == [("p", "Paid"), ("un", "Unpaid")]
    assert any(a["kind"] == "option_labels" for a in built.assumptions)


def test_two_codes_never_get_the_same_label():
    labels = [{"value": "p", "label": "Paid"}, {"value": "un", "label": "paid"}]
    fields = [_field("Name", role="title"), _field("Paid", "enum", options=["p", "un"])]
    fields[1]["option_labels"] = labels
    paid = _field_doc(_table(_build(_orders(fields=fields)), "Orders"), "Paid")
    assert [o["label"] for o in paid["options"]] == ["Paid", "un"]


def test_a_repeating_title_is_replaced_by_a_column_that_names_records():
    built = _build(_orders())
    table = _table(built, "Orders")
    titles = [f["label"] for f in table["fields"] if f.get("display_role") == "title"]
    assert titles == ["Name"]  # "ripe" doesn't tell orders apart; the name does
    assert any(a["kind"] == "title_choice" and a["field"] == "Details" for a in built.assumptions)
    parse_ssd(built.document)


def test_with_nothing_that_names_records_the_record_number_does():
    fields = [_field("Details", role="title"), _field("Qty", "integer")]
    table = _table(_build(_orders(fields=fields)), "Orders")
    titles = [f for f in table["fields"] if f.get("display_role") == "title"]
    assert len(titles) == 1 and titles[0].get("generated")  # ORD-001, ORD-002...


def test_a_title_left_out_falls_back_to_a_column_that_names_records():
    fields = [_field("Details"), _field("Name"), _field("Qty", "integer")]
    table = _table(_build(_orders(fields=fields)), "Orders")
    assert _field_doc(table, "Name").get("display_role") == "title"


def test_rows_the_design_says_arent_records_are_checked_against_the_file():
    built = _build(_orders(skip_rows=[7, 2], skip_reason="a heading inside the list"))
    plan = built.plan[_table(built, "Orders")["id"]]
    # Row 7 leaves the name and amount empty; row 2 looks like every other order.
    assert plan["skip_rows"] == {"7": "a heading inside the list"}
    kept = [a for a in built.assumptions if a["kind"] == "rows_kept"]
    assert kept and "2" in kept[0]["message"]


def test_starter_reports_follow_the_design():
    # A Qty column on a table with no date reads as stock to the structure rules alone.
    plain = parse_ssd(_build(_orders()).document)
    assert stock_levels(plain) is not None
    chosen = parse_ssd(_build(_orders(starter_reports=[])).document)
    assert stock_levels(chosen) is None
    assert plan_starters(chosen) == []
    kept = parse_ssd(_build(_orders(starter_reports=["stock_levels"])).document)
    assert stock_levels(kept) is not None
