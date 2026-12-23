"""The design's say on messy files, each checked by code against the file: code labels,
rows that aren't records, a sensible name for each record, and which starter reports fit."""

from apps.ai.proposal import (
    CodeLabel,
    Proposal,
    SourceSheet,
    build_ssd,
    unexplained_codes,
    with_code_labels,
)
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


def _options(built, label):
    orders = built.document["tables"][0]
    return [
        (o["key"], o["label"])
        for o in next(f for f in orders["fields"] if f["label"] == label)["options"]
    ]


def test_plain_choices_beside_the_files_codes_become_the_codes_labels():
    """Choices the design wrote in plain words while the file holds codes: one choice each,
    never "Paid, Unpaid, p, un" side by side."""
    pairs = [{"value": "p", "label": "Paid"}, {"value": "un", "label": "Unpaid"}]
    swapped = [{"value": "Paid", "label": "p"}, {"value": "Unpaid", "label": "un"}]
    for labels in (pairs, swapped, None):
        for options in (["Paid", "Unpaid"], ["p", "un", "Paid", "Unpaid"]):
            built = _build(
                _orders(
                    fields=[
                        _field("Name"),
                        _field("Paid", "enum", options=options, option_labels=labels),
                    ]
                )
            )
            parse_ssd(built.document)
            assert sorted(_options(built, "Paid")) == [("p", "Paid"), ("un", "Unpaid")]
            assert not [a for a in built.assumptions if a["kind"] == "options_from_file"]


def test_a_code_that_fits_two_choices_is_left_for_the_ai_to_explain():
    fields = [_field("Paid", "enum", options=["Paid", "Pending", "Unpaid"])]
    built = _build(_orders(fields=fields))
    assert ("p", "p") in _options(built, "Paid") and ("un", "Unpaid") in _options(built, "Paid")
    proposal = Proposal(tables=[_orders(fields=fields)])
    (left,) = unexplained_codes(proposal, [SHEET])
    assert (left["column"], left["codes"]) == ("Paid", ["p"])
    answer = CodeLabel(table="Orders", field="Paid", value="p", label="Paid")
    built = build_ssd(with_code_labels(proposal, [answer]), [SHEET], currency="NGN")
    assert sorted(_options(built, "Paid")) == [
        ("p", "Paid"),
        ("pending", "Pending"),
        ("un", "Unpaid"),
    ]


COUNTS = SourceSheet(
    file="orders.xlsx",
    sheet="Sheet1",
    headers=["Name", "Qty", "Sizes"],
    rows=[
        ["Ada", "3", "2 large 1 small"],
        ["Bayo", "2", "1 large 1 small"],
        ["Chi", "4", "2 large 2 small"],
        ["Dele", "5", "all large"],
        ["Eko", "2", "gift, 2k deposit"],
    ],
    row_numbers=[2, 3, 4, 5, 6],
)


def _counted(*fields):
    built = build_ssd(
        Proposal(
            tables=[
                _orders(fields=[_field("Name"), _field("Qty", "integer", role="quantity"), *fields])
            ]
        ),
        [COUNTS],
        currency="NGN",
    )
    parse_ssd(built.document)
    labels = {f["id"]: f["label"] for f in built.document["tables"][0]["fields"]}
    counts = {
        labels[m["field"]]: m["count"] for m in built.document["source_mappings"] if m.get("count")
    }
    return list(labels.values()), counts


def test_kinds_counted_in_words_become_number_fields():
    kinds = {"kinds": ["large", "small"], "total_column": "Qty"}
    expected = {"Large": {"word": "large", **kinds}, "Small": {"word": "small", **kinds}}
    asked = [
        _field("Large", "integer", col="Sizes", count_word="large", count_total_column="Qty"),
        _field("Small", "integer", col="Sizes", count_word="small", count_total_column="Qty"),
    ]
    # Asked for by the design, with the text kept; asked for without the text or without
    # saying what is counted; and missed by the design altogether.
    labels, counts = _counted(_field("Sizes"), *asked)
    assert (labels[-3:], counts) == (["Sizes", "Large", "Small"], expected)
    labels, counts = _counted(*[{**f, "count_word": None} for f in asked])
    assert "Sizes" in labels and counts == expected
    labels, counts = _counted(_field("Sizes"))
    assert counts == expected


def test_a_kind_the_file_never_mentions_is_not_added():
    asked = _field("Medium", "integer", col="Sizes", count_word="medium")
    labels, counts = _counted(_field("Sizes"), asked)
    assert "Medium" not in labels and set(counts) == {"Large", "Small"}
