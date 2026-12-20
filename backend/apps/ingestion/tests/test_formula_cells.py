"""Formula cells a workbook saved no result for are worked out from their own formulas."""

import io
from datetime import date
from decimal import Decimal

from openpyxl import Workbook

from apps.ingestion.parsing import read_file
from apps.ingestion.profiling import split_sheets


def workbook() -> bytes:
    """Chained formulas across sheets, saved with no results (as programs write them), and a
    cost whose formula differs from row to row."""
    wb = Workbook()
    parts = wb.active
    parts.title = "Parts"
    parts.append(["Part", "Unit cost"])
    parts.append(["Oak", 1000])
    parts.append(["Pine", 400])
    items = wb.create_sheet("Items")
    items.append(["Item", "Part", "Material cost", "Labour", "Total cost", "Price"])
    part = "INDEX(Parts!$B$2:$B$3,MATCH(B{r},Parts!$A$2:$A$3,0))"
    items.append(["Table", "Oak", "=18*" + part.format(r=2), 500, "=C2+D2", 30000])
    items.append(["Stool", "Pine", "=3*" + part.format(r=3), 200, "=C3+D3", 3000])
    orders = wb.create_sheet("Orders")
    orders.append(["Order", "Item", "Qty", "Revenue", "Cost", "Profit"])
    look = "=C{r}*INDEX(Items!${c}$2:${c}$3,MATCH(B{r},Items!$A$2:$A$3,0))"
    for r, (order, item, qty) in enumerate([("O1", "Table", 2), ("O2", "Stool", 5)], start=2):
        revenue, cost = look.format(r=r, c="F"), look.format(r=r, c="E")
        orders.append([order, item, qty, revenue, cost, f"=D{r}-E{r}"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _values(sheet, column):
    i = sheet.headers.index(column)
    return [row.cells[i] for row in sheet.rows]


def test_chained_formulas_with_no_saved_results_are_worked_out():
    sheets = {s.name: s for s in split_sheets(read_file("shop.xlsx", workbook()))}
    items, orders = sheets["Items"], sheets["Orders"]
    # Each row's own formula: 18 boards of oak for a table, 3 of pine for a stool.
    assert _values(items, "Material cost") == ["18000", "1200"]
    assert items.formulas["Material cost"].varies
    assert not items.formulas["Total cost"].varies
    assert _values(items, "Total cost") == ["18500", "1400"]
    assert _values(orders, "Revenue") == ["60000", "15000"]
    assert _values(orders, "Cost") == ["37000", "7000"]
    assert _values(orders, "Profit") == ["23000", "8000"]
    assert sum(Decimal(v) for v in _values(orders, "Profit")) == 31000


def test_a_formula_that_differs_by_row_stays_typed_in():
    from apps.ai.proposal import Proposal, build_ssd
    from apps.ingestion.pipeline import _source_sheet

    def f(label, kind, column=None, **kw):
        return {"label": label, "kind": kind, "source_column": column or label, **kw}

    proposal = {
        "abstain": False,
        "business_summary": "Furniture.",
        "confidence": 0.9,
        "assumptions": [],
        "tables": [
            {
                "label": "Parts",
                "source_file": "shop.xlsx",
                "source_sheet": "Parts",
                "fields": [f("Part", "text", role="title", unique=True), f("Unit cost", "money")],
            },
            {
                "label": "Items",
                "source_file": "shop.xlsx",
                "source_sheet": "Items",
                "fields": [
                    f("Item", "text", role="title", unique=True),
                    f("Part", "link", links_to="Parts", link_sentence="Each item uses a part"),
                    f("Material cost", "money"),
                    f("Labour", "money"),
                    f("Total cost", "money"),
                ],
            },
        ],
    }
    sheets = split_sheets(read_file("shop.xlsx", workbook()))
    built = build_ssd(
        Proposal.model_validate(proposal),
        [_source_sheet("shop.xlsx", s) for s in sheets],
        currency="NGN",
    )
    items = next(t for t in built.document["tables"] if t["label"] == "Items")
    fields = {x["label"]: x for x in items["fields"]}
    assert not fields["Material cost"].get("rule")
    assert fields["Total cost"]["rule"]["kind"] == "formula"
    assert any(
        "different on different rows" in a["message"]
        for a in built.assumptions
        if a["kind"] == "formula_kept"
    )


def credit_book() -> bytes:
    """Text, date and lookup formulas across sheets, saved with no results: a sale on
    credit looks up its customer and date by an ID-like code, adds days to a date, and
    sorts itself into a bucket with text conditions."""
    wb = Workbook()
    orders = wb.active
    orders.title = "Orders"
    orders.append(["Invoice", "Customer", "Date", "Payment", "Terms", "Paid"])
    orders.append(["INV-001", "Ada Stores", date(2026, 1, 20), "Credit - 30 days", None, None])
    orders.append(["INV-002", "Bayo Hotel", date(2026, 3, 5), "Cash", None, None])
    for r in (2, 3):
        orders[f"E{r}"] = f'=IF(LEFT(D{r},6)="Credit","On credit","Paid upfront")'
        orders[f"F{r}"] = (
            f'=IF(E{r}="Paid upfront",0,SUMIF(Credit!$B$2:$B$3,A{r},Credit!$F$2:$F$3))'
        )
    credit = wb.create_sheet("Credit")
    credit.append(["Ref", "Invoice", "Customer", "Order date", "Due", "Owed", "Days late"])
    for r, (ref, inv, owed) in enumerate([("C1", "INV-001", 5000), ("C2", "INV-002", 0)], 2):
        look = "=INDEX(Orders!${c}$2:${c}$3,MATCH(B{r},Orders!$A$2:$A$3,0))"
        credit.append(
            [
                ref,
                inv,
                look.format(c="B", r=r),
                look.format(c="C", r=r),
                f"=D{r}+30",
                owed,
                f"=IF(F{r}<=0,0,MAX(0,DATE(2026,3,1)-E{r}))",
            ]
        )
    credit["H1"] = "Bucket"
    credit["H2"] = '=IF(G2=0,"Current",IF(G2<=30,"1-30 days","Over 30"))'
    credit["H3"] = '=IF(G3=0,"Current",IF(G3<=30,"1-30 days","Over 30"))'
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_text_date_and_lookup_formulas_are_worked_out():
    sheets = {s.name: s for s in split_sheets(read_file("credit.xlsx", credit_book()))}
    orders, credit = sheets["Orders"], sheets["Credit"]
    assert _values(credit, "Customer") == ["Ada Stores", "Bayo Hotel"]
    assert _values(credit, "Order date") == ["2026-01-20", "2026-03-05"]
    assert _values(credit, "Due") == ["2026-02-19", "2026-04-04"]  # a date plus days
    assert _values(credit, "Days late") == ["10", "0"]  # one date minus another
    assert _values(credit, "Bucket") == ["1-30 days", "Current"]
    assert _values(orders, "Terms") == ["On credit", "Paid upfront"]
    # A total nested inside a condition, matched on an ID-like code.
    assert _values(orders, "Paid") == ["5000", "0"]


def test_id_like_codes_stay_text():
    from apps.ai.rule_check import cell_value

    assert cell_value("INV-70001") == "INV-70001"
    assert cell_value("SKU100") == "SKU100"
    assert cell_value("NGN 1,200.50") == Decimal("1200.50")
    assert cell_value("₦1,200") == Decimal("1200")
    assert cell_value("(30)") == Decimal("-30")


def test_unknown_functions_and_loops_leave_cells_empty():
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    ws.append(["A", "B", "C"])
    ws.append([1, "=WEBSERVICE(A2)", "=C2+1"])
    out = io.BytesIO()
    wb.save(out)
    sheet = split_sheets(read_file("s.xlsx", out.getvalue()))[0]
    assert _values(sheet, "B") == [""]
    assert _values(sheet, "C") == [""]
