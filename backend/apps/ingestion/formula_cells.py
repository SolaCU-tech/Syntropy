"""Work out formula cells a workbook saved no result for (ADR-32).

A workbook written by a program, or saved without recalculating, has formulas but no saved
results, so its formula columns read as empty. Each such cell is worked out from its own
formula, the way the spreadsheet would show it: the formula is read as text into Syntropy's
rule language (``formulas.translate``) and worked out on the file's rows, never run. Cells
that read other formula cells are worked out after them (a few passes), and a formula we
can't read leaves its cell empty, as before.

Every row uses its own formula, so a column whose formula differs from row to row (a
different quantity of material per product) gets the right value on every row.
"""

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from .formulas import Context, Untranslatable, translate

PASSES = 6
PLACES = Decimal("1e-10")


def work_out_formula_cells(sheets: list[Any]) -> int:
    """Fill empty formula cells in ``sheets`` (SheetData, changed in place). Returns how
    many cells were filled."""
    from apps.ai.rule_check import RowChecker

    letters = {s.name: s.letters for s in sheets}
    pending: list[tuple[Any, int, int, dict[str, Any], set[tuple[str, str]]]] = []
    # Columns with formula cells still empty: what reads them waits for them.
    empty: dict[tuple[str, str], int] = {}
    for sheet in sheets:
        index = {row.number: i for i, row in enumerate(sheet.rows)}
        for header, formula in sheet.formulas.items():
            c = sheet.headers.index(header)
            for number, text in formula.per_row.items():
                i = index.get(number)
                if i is None or sheet.rows[i].get(c).strip():
                    continue  # a totals row, or the file saved a result
                empty[(sheet.name, header)] = empty.get((sheet.name, header), 0) + 1
                try:
                    rule = translate(text, Context(sheet.name, number, letters))
                except (Untranslatable, ValueError, IndexError):
                    continue  # stays empty, and so does whatever reads it
                reads = _reads(rule, sheet.name) - {(sheet.name, header)}
                pending.append((sheet, c, i, rule, reads))
    filled = 0
    for _ in range(PASSES):
        checker = RowChecker([_view(s) for s in sheets])
        waiting = []
        for item in pending:
            sheet, c, i, rule, reads = item
            if any(empty.get(col) for col in reads):
                waiting.append(item)
                continue
            try:
                value = checker.work_out(rule, checker.sheet(sheet.name), sheet.rows[i].cells)
            except (KeyError, ArithmeticError, ValueError):
                value = None
            text = _text(value)
            if text:
                sheet.rows[i].cells[c] = text
                filled += 1
            key = (sheet.name, sheet.headers[c])
            empty[key] -= 1
        if not waiting or len(waiting) == len(pending):
            break
        pending = waiting
    return filled


def _reads(rule: dict[str, Any], sheet: str) -> set[tuple[str, str]]:
    """Every (sheet, column) a rule in column names reads."""
    out: set[tuple[str, str]] = set()

    def walk(node: Any, here: str) -> None:
        if isinstance(node, list):
            for n in node:
                walk(n, here)
        elif isinstance(node, dict):
            if "col" in node:
                look = node.get("lookup")
                if look:
                    out.update({(look["sheet"], node["col"]), (look["sheet"], look["key"])})
                    out.add((here, look["match"]))
                else:
                    out.add((here, node["col"]))
                return
            for v in node.values():
                walk(v, here)

    if rule["kind"] == "total":
        out.update({(rule["sheet"], rule["key"]), (sheet, rule["match"])})
        walk(rule.get("of"), rule["sheet"])
        walk(rule.get("where"), rule["sheet"])
    else:
        walk(rule["expr"], sheet)
    return out


def _view(sheet: Any) -> SimpleNamespace:
    # The same row lists: a value filled in is seen by the next cells that read it.
    return SimpleNamespace(
        sheet=sheet.name,
        headers=sheet.headers,
        rows=[r.cells for r in sheet.rows],
        row_numbers=[r.number for r in sheet.rows],
    )


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        rounded = value.quantize(PLACES) if value.as_tuple().exponent < -10 else value
        text = format(rounded.normalize(), "f")
        return "0" if text in ("-0", "") else text
    return str(value)
