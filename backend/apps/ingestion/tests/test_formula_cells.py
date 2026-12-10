"""Formula cells a workbook saved no result for are worked out from their own formulas."""

import io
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
