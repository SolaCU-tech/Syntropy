"""The owner's spreadsheet formulas become worked-out fields (ADR-32), in any business."""

import pytest

from apps.ai.evaluation.runner import case_sources, load_cases
from apps.ai.proposal import Proposal, build_ssd
from apps.ingestion.formulas import Context, Untranslatable, readable, translate
from apps.ingestion.pipeline import _source_sheet
from apps.schema_registry.ssd import parse_ssd

LETTERS = {
    "Sales": {
        "A": "Receipt",
        "B": "Customer",
        "C": "Product",
        "D": "Channel",
        "E": "Qty",
        "F": "Price",
        "J": "Status",
    },
    "Products": {"A": "Name", "B": "Retail", "C": "Bulk"},
}
CTX = Context("Sales", 2, LETTERS)


def test_row_arithmetic_reads_in_column_names():
    assert translate("=E2*F2*(1-0.5)", CTX) == {
        "kind": "formula",
        "expr": {
            "op": "*",
            "args": [
                {"col": "Qty"},
                {"col": "Price"},
                {"op": "-", "args": [{"number": "1"}, {"number": "0.5"}]},
            ],
        },
    }


def test_a_condition_with_lookups():
    rule = translate(
        '=IF(D2="Bulk",INDEX(Products!$C$2:$C$9,MATCH(C2,Products!$A$2:$A$9,0)),'
        "INDEX(Products!$B$2:$B$9,MATCH(C2,Products!$A$2:$A$9,0)))",
        CTX,
    )
    case = rule["expr"]["if"][0]
    assert case["when"] == {"left": {"col": "Channel"}, "is": "eq", "right": {"text": "Bulk"}}
    assert case["then"] == {
        "col": "Bulk",
        "lookup": {"sheet": "Products", "key": "Name", "match": "Product"},
    }


def test_totals_with_conditions():
    rule = translate(
        '=SUMIFS(Sales!$E$2:$E$9,Sales!$C$2:$C$9,A2,Sales!$J$2:$J$9,"<>Cancelled")',
        Context("Products", 2, LETTERS),
    )
    assert rule == {
        "kind": "total",
        "sheet": "Sales",
        "agg": "sum",
        "key": "Product",
        "match": "Name",
        "of": {"col": "Qty"},
        "where": {"left": {"col": "Status"}, "is": "ne", "right": {"text": "Cancelled"}},
    }


@pytest.mark.parametrize(
    "formula",
    [
        "=E3*2",
        '=A2&" "&B2',
        "=TODAY()-E2",
        "=SUM(E2:E9)",
        "=E2^2",
        "=VLOOKUP(C2,Products!A:C,2,TRUE)",
    ],
)
def test_other_shapes_are_left_typed_in(formula):
    with pytest.raises(Untranslatable):
        translate(formula, CTX)


def test_formulas_read_for_people():
    text = '=IF(D2="Bulk (E2)",INDEX(Products!$C$2:$C$9,MATCH(C2,Products!$A$2:$A$9,0)),E2*F2)'
    assert readable(text, "Sales", LETTERS) == (
        '=IF([Channel]="Bulk (E2)",INDEX(Products![Bulk],MATCH([Product],Products![Name],0)),'
        "[Qty]*[Price])"
    )


def _built():
    case = load_cases(["12"])[0]
    sources = case_sources(case)
    built = build_ssd(
        Proposal.model_validate(case["gold_proposal"]),
        [_source_sheet(s.file, sheet) for s in sources for sheet in s.sheets],
        currency="NGN",
    )
    return built


def field(doc, table, label):
    t = next(t for t in doc["tables"] if t["label"] == table)
    return next(f for f in t["fields"] if f["label"] == label)


def test_the_design_takes_the_owners_formulas():
    built = _built()
    doc = built.document
    parse_ssd(doc)
    price = field(doc, "Sales", "Unit price")
    assert price["rule"]["kind"] == "fill"  # looked up from the product: kept as on the day
    assert price["rule"]["origin"] == "formula"
    case = price["rule"]["expr"]["if"][0]
    assert case["when"]["is"] == "in" and case["when"]["values"] == ["clinic_supply"]
    assert field(doc, "Sales", "Net amount")["rule"]["kind"] == "formula"
    assert field(doc, "Sales", "Cost")["rule"]["kind"] == "fill"
    assert field(doc, "Sales", "Profit")["rule"]["kind"] == "formula"
    sold = field(doc, "Products", "Units sold")["rule"]
    assert sold["kind"] == "total" and sold["agg"] == "sum"
    assert sold["where"] == {
        "left": {"field": field(doc, "Sales", "Status")["id"]},
        "is": "not_in",
        "values": ["cancelled"],
    }
    assert field(doc, "Customers", "Total orders")["rule"]["agg"] == "count"
    words = field(doc, "Sales", "Unit price")["description"]
    assert words == (
        "Worked out: Bulk price of the product when Channel is one of “Clinic Supply”; "
        "otherwise Retail price of the product."
    )
    messages = [a["message"] for a in built.assumptions if a["kind"] == "worked_out"]
    assert any(
        m.startswith(
            "Lifetime spend in Customers is worked out from your formula: the total of Net "
            "amount in Sales, counting only those where Status is not one of “Cancelled”"
        )
        for m in messages
    )


def test_a_formula_column_the_design_left_out_is_added():
    case = load_cases(["12"])[0]
    sales = next(t for t in case["gold_proposal"]["tables"] if t["label"] == "Sales")
    sales["fields"] = [f for f in sales["fields"] if f["label"] != "Profit"]
    sources = case_sources(case)
    built = build_ssd(
        Proposal.model_validate(case["gold_proposal"]),
        [_source_sheet(s.file, sheet) for s in sources for sheet in s.sheets],
        currency="NGN",
    )
    assert field(built.document, "Sales", "Profit")["rule"]["kind"] == "formula"


# Rules the AI proposes when the file has no formulas (a CSV, a typed-up sheet): checked
# against the rows before they are trusted.


def _letters(headers):
    from apps.ingestion.profiling import column_letter

    return {column_letter(i): h for i, h in enumerate(headers)}


def _sheet(name, headers, rows):
    from apps.ai.proposal import SourceSheet

    return SourceSheet(
        file="book.csv",
        sheet=name,
        headers=headers,
        letters=_letters(headers),
        rows=rows,
        row_numbers=list(range(2, len(rows) + 2)),
    )


ITEMS = ["Item", "Rate", "Unit"]
JOBS = ["Job", "Item", "Hours", "Rate", "Charge"]


def _ai_build(jobs_rows, charge_rule, *, extra_fields=None):
    def f(label, kind, column=None, **kw):
        return {"label": label, "kind": kind, "source_column": column, **kw}

    proposal = {
        "abstain": False,
        "business_summary": "Hourly work.",
        "confidence": 0.9,
        "assumptions": [],
        "tables": [
            {
                "label": "Items",
                "source_file": "book.csv",
                "source_sheet": "Items",
                "fields": [
                    f("Item", "text", "Item", role="title", unique=True, required=True),
                    f("Rate", "money", "Rate"),
                ],
            },
            {
                "label": "Jobs",
                "source_file": "book.csv",
                "source_sheet": "Jobs",
                "fields": [
                    f("Job", "text", "Job", role="title", unique=True, required=True),
                    f(
                        "Item",
                        "link",
                        "Item",
                        links_to="Items",
                        link_sentence="Each job is for one item",
                    ),
                    f("Hours", "decimal", "Hours"),
                    f("Rate", "money", "Rate"),
                    f("Charge", "money", "Charge", worked_out=charge_rule),
                    *(extra_fields or []),
                ],
            },
        ],
    }
    sources = [
        _sheet("Items", ITEMS, [["Plan", "100", "h"], ["Build", "200", "h"]]),
        _sheet("Jobs", JOBS, jobs_rows),
    ]
    return build_ssd(Proposal.model_validate(proposal), sources, currency="NGN")


def test_an_ai_rule_every_row_agrees_with_is_used():
    built = _ai_build(
        [["J1", "Plan", "2", "100", "200"], ["J2", "Build", "1.5", "200", "300.00"]],
        "=[Hours]*[Rate]",
    )
    rule = field(built.document, "Jobs", "Charge")["rule"]
    assert rule["kind"] == "formula" and rule["origin"] == "data"
    message = next(a["message"] for a in built.assumptions if a["kind"] == "worked_out")
    assert "checked it against your 2 rows in Jobs and all agree" in message
    assert not [f for f in built.flags if f.get("kind") == "rule_mismatch"]


def test_an_ai_rule_with_no_values_to_check_is_the_ais_reasoning():
    built = _ai_build([["J1", "Plan", "2", "100", ""]], "=[Hours]*[Rate]")
    rule = field(built.document, "Jobs", "Charge")["rule"]
    assert rule["origin"] == "ai"
    message = next(a["message"] for a in built.assumptions if a["kind"] == "worked_out")
    assert "the AI's reasoning" in message


def test_an_ai_rule_the_rows_contradict_waits_for_the_owner():
    built = _ai_build(
        [["J1", "Plan", "2", "100", "200"], ["J2", "Build", "1", "200", "250"]],
        "=[Hours]*[Rate]",
    )
    assert "rule" not in field(built.document, "Jobs", "Charge")
    flag = next(f for f in built.flags if f.get("kind") == "rule_mismatch")
    assert "1 of 2 rows in Jobs don't match (row 3)" in flag["message"]
    assert flag["rule"]["kind"] == "formula"


def test_an_ai_lookup_is_checked_through_the_other_sheet():
    built = _ai_build(
        [["J1", "Plan", "2", "100", "100"], ["J2", "Build", "1", "200", "200"]],
        "=INDEX(Items![Rate],MATCH([Item],Items![Item],0))",
    )
    rule = field(built.document, "Jobs", "Charge")["rule"]
    assert rule["kind"] == "fill" and rule["origin"] == "data"


def test_the_ai_may_add_a_field_the_file_lacks():
    built = _ai_build(
        [["J1", "Plan", "2", "100", "200"]],
        "=[Hours]*[Rate]",
        extra_fields=[{"label": "Charge with tax", "kind": "money", "worked_out": "=[Charge]*1.1"}],
    )
    rule = field(built.document, "Jobs", "Charge with tax")["rule"]
    assert rule["origin"] == "ai" and rule["kind"] == "formula"
    parse_ssd(built.document)


def test_the_latest_row_and_largest_by_condition():
    ctx = Context("Products", 2, LETTERS)
    assert translate("=XLOOKUP(A2,Sales!C:C,Sales!F:F,,0,-1)", ctx) == {
        "kind": "total",
        "sheet": "Sales",
        "agg": "latest",
        "key": "Product",
        "match": "Name",
        "of": {"col": "Price"},
    }
    assert translate("=MAXIFS(Sales!F:F,Sales!C:C,A2)", ctx)["agg"] == "max"
    # XLOOKUP's first match is a plain lookup, like INDEX/MATCH.
    assert translate("=XLOOKUP(C2,Products!A:A,Products!B:B)", CTX)["expr"] == {
        "col": "Retail",
        "lookup": {"sheet": "Products", "key": "Name", "match": "Product"},
    }


def test_an_ai_latest_value_is_checked_on_the_last_matching_row():
    from apps.ai.rule_check import RowChecker

    sales = _sheet("Sales", ["Product", "Price"], [["Plan", "100"], ["Plan", "120"]])
    items = _sheet("Items", ["Item", "Last price"], [["Plan", "120"]])
    rule = {
        "kind": "total",
        "sheet": "Sales",
        "agg": "latest",
        "key": "Product",
        "match": "Item",
        "of": {"col": "Price"},
    }
    assert RowChecker([sales, items]).check(rule, "Items", "Last price").agrees


# Choice lists hold every value in the file (only slips are asked about).


def test_every_value_in_the_file_becomes_a_choice():
    from apps.ai.proposal import complete_options

    values = (
        ["Living Room"] * 14
        + ["Home & Office"] * 8
        + ["Commercial & Hospitality"] * 6
        + ["Storage & Entry"] * 2
        + ["home  &  office"]  # the same choice, spaced and cased differently
    )
    labels, added = complete_options(["Living Room", "Home & Office"], values)
    assert added == ["Commercial & Hospitality", "Storage & Entry"]
    assert labels == ["Living Room", "Home & Office", *added]


def test_slips_are_left_for_the_owner():
    from apps.ai.proposal import complete_options

    values = ["Paid"] * 20 + ["Piad"] + ["Home and Office"] + ["Home & Office"] * 5
    _labels, added = complete_options(["Paid", "Home & Office"], values)
    assert added == []


def test_a_build_takes_the_choices_from_the_whole_column():
    rows = [["Plan", c] for c in ["Basic"] * 30 + ["Premium"] * 3 + ["Corporate Plus"] * 2]
    source = _sheet("Plans", ["Plan", "Tier"], rows)
    proposal = {
        "abstain": False,
        "business_summary": "Plans.",
        "confidence": 0.9,
        "assumptions": [],
        "tables": [
            {
                "label": "Plans",
                "source_file": "book.csv",
                "source_sheet": "Plans",
                "one_record_per": "row",
                "fields": [
                    {"label": "Plan", "kind": "text", "source_column": "Plan", "role": "title"},
                    {
                        "label": "Tier",
                        "kind": "enum",
                        "source_column": "Tier",
                        "options": ["Basic", "Premium"],
                    },
                ],
            }
        ],
    }
    built = build_ssd(Proposal.model_validate(proposal), [source], currency="NGN")
    tier = field(built.document, "Plans", "Tier")
    assert [o["label"] for o in tier["options"]] == ["Basic", "Premium", "Corporate Plus"]
    assert any(a["kind"] == "options_from_file" for a in built.assumptions)


def test_ai_rules_name_tables_and_fields_as_the_design_does():
    """The AI names another sheet by the table read from it, in any case or with spaces,
    and columns by field labels: all read as the file's own sheets and columns."""
    from apps.ingestion.formulas import translate_named

    letters = {"sales_log": {"A": "Receipt No", "B": "Amount"}, "Products": {"A": "Name"}}
    rule = translate_named(
        "=SUMIFS(Sale items![Amount], Sale items![Receipt], [Receipt No])",
        "sales_log",
        letters,
        aliases={"Sale items": "sales_log"},
        field_names={"Sale items": {"Receipt": "Receipt No"}},
        split=True,
    )
    assert rule["kind"] == "total"
    assert translate_named("=COUNTIF(products![Name], [Receipt No])", "sales_log", letters)
    with pytest.raises(Untranslatable):
        translate_named(
            "=SUMIFS(Sale items![Amount], Sale items![Receipt], [Receipt No])",
            "sales_log",
            letters,
            aliases={"Sale items": "sales_log"},
        )


def test_a_row_with_text_where_a_number_belongs_doesnt_contradict_a_rule():
    # "1k" in Rate is its own question; the rule isn't doubted because of that row.
    built = _ai_build(
        [["J1", "Plan", "2", "100", "200"], ["J2", "Build", "1", "1k", "1000"]],
        "=[Hours]*[Rate]",
    )
    assert field(built.document, "Jobs", "Charge")["rule"]["kind"] == "formula"
    assert not [f for f in built.flags if f.get("kind") == "rule_mismatch"]


def test_false_written_as_a_function_is_an_exact_match():
    plain = translate("=VLOOKUP(C2,Products!A:B,2,FALSE)", CTX)
    assert translate("=VLOOKUP(C2,Products!A:B,2,FALSE())", CTX) == plain


def _orders_build(rows):
    """Orders with a status: Balance is Amount − Paid, except where a status says otherwise."""
    headers = ["Order", "Amount", "Paid", "Balance", "Status", "Channel"]

    def f(label, kind, column, **kw):
        return {"label": label, "kind": kind, "source_column": column, **kw}

    proposal = {
        "abstain": False,
        "business_summary": "Orders paid over time.",
        "confidence": 0.9,
        "assumptions": [],
        "tables": [
            {
                "label": "Orders",
                "source_file": "book.csv",
                "source_sheet": "Orders",
                "fields": [
                    f("Order", "text", "Order", role="title", unique=True, required=True),
                    f("Amount", "money", "Amount"),
                    f("Paid", "money", "Paid"),
                    f("Balance", "money", "Balance", worked_out="=[Amount]-[Paid]"),
                    f("Status", "enum", "Status", options=["Open", "Done", "Void"]),
                    f("Channel", "enum", "Channel", options=["Shop", "Web"]),
                ],
            }
        ],
    }
    sources = [_sheet("Orders", headers, rows)]
    return build_ssd(Proposal.model_validate(proposal), sources, currency="NGN")


def _orders(void_balance="0", void_channel=("Web", "Shop")):
    rows = [
        [f"O{i}", "100", str(i * 10), str(100 - i * 10), ["Open", "Done"][i % 2], "Shop"]
        for i in range(1, 7)
    ]
    rows += [
        ["O7", "300", "0", void_balance, "Void", void_channel[0]],
        ["O8", "250", "0", "0", "Void", void_channel[1]],
    ]
    return rows


def test_rows_a_rule_misses_that_share_one_status_become_its_exception():
    built = _orders_build(_orders())
    rule = field(built.document, "Orders", "Balance")["rule"]
    assert rule["origin"] == "data"
    case = rule["expr"]["if"][0]
    assert case["when"]["is"] == "in" and case["when"]["values"] == ["void"]
    assert case["then"] == {"number": "0"}
    assert not [f for f in built.flags if f.get("kind") == "rule_mismatch"]
    message = next(a["message"] for a in built.assumptions if a["kind"] == "worked_out")
    assert "the 2 where Status is Void hold 0" in message


@pytest.mark.parametrize(
    "rows",
    [
        _orders(void_balance="300"),  # one void order does follow the rule: one odd row left
        [*_orders()[:7]],  # a single odd row could be anything
        [*_orders()[:7], ["O8", "250", "0", "0", "Done", "Shop"]],  # two odd rows, no one reason
    ],
)
def test_misses_no_single_value_explains_are_still_asked(rows):
    built = _orders_build(rows)
    assert "rule" not in field(built.document, "Orders", "Balance")
    assert [f for f in built.flags if f.get("kind") == "rule_mismatch"]


def test_a_sheet_of_records_is_never_left_out_silently():
    from apps.ai.proposal import missed_sheets

    sources = [
        _sheet("Items", ITEMS, [["Plan", "100", "h"], ["Build", "200", "h"]]),
        _sheet(
            "Jobs", JOBS, [["J1", "Plan", "2", "100", "200"], ["J2", "Build", "1", "200", "200"]]
        ),
        _sheet("Totals", ["What", "Amount"], [["All jobs", "400"], ["Hours", "3"]]),
    ]
    proposal = Proposal.model_validate(
        {
            "tables": [
                {
                    "label": "Jobs",
                    "source_file": "book.csv",
                    "source_sheet": "Jobs",
                    "fields": [{"label": "Job", "kind": "text", "source_column": "Job"}],
                }
            ],
            "left_out_sheets": ["Totals: sums of the other sheets"],
        }
    )
    assert [s.sheet for s in missed_sheets(proposal, sources)] == ["Items"]
