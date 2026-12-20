"""Deterministic profiling of uploaded sheets (spec section 7, step 2; section 16, step 4).

Finds the header row (it isn't always row 1), drops blank spacer rows, sets totals rows
aside, and describes each column: how full it is, how many distinct values it has, sample
values, and which logical types its values fit. The profile is what the AI sees instead of
the whole file, and what the onboarding file card shows.
"""

import math
import re
from dataclasses import dataclass, field
from typing import Any

from . import cells
from .parsing import RawSheet

HEADER_SCAN_ROWS = 15
PREVIEW_ROWS = 5
SAMPLE_VALUES = 6
MAX_SAMPLE_LENGTH = 80

_TOTALS_RE = re.compile(r"^(grand\s*)?(sub\s*)?totals?\b|^sum\b", re.IGNORECASE)


@dataclass
class DataRow:
    number: int  # 1-based row number in the source sheet, for provenance
    cells: list[str]

    def get(self, index: int) -> str:
        return self.cells[index] if index < len(self.cells) else ""


@dataclass
class SheetFormula:
    text: str  # as written, e.g. "=G2*H2"
    row: int  # 1-based sheet row the text was written for
    count: int  # data rows with a formula in this column
    # Every row's formula (1-based sheet row -> text), and whether they differ from row to
    # row beyond pointing at their own row ("=18*F2" on one row, "=14*F3" on the next).
    per_row: dict[int, str] = field(default_factory=dict)
    varies: bool = False


_CELL = re.compile(r"(?<![A-Za-z_\d.$])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\d(])")


def formula_shape(text: str, row: int) -> str:
    """A formula with this row's own references made relative, so the same formula copied
    down a column has one shape: "=G2*H2" on row 2 and "=G3*H3" on row 3 are alike."""
    parts = re.split(r'("(?:[^"]|"")*")', text)

    def relative(m: re.Match) -> str:
        if m.group(3):
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}R[{int(m.group(4)) - row}]"

    return "".join(p if p.startswith('"') else _CELL.sub(relative, p) for p in parts)


def split_sheets(raws: list[RawSheet]) -> list["SheetData"]:
    """Split every sheet of a file, then work out formula cells the file saved no result
    for (ADR-32), so every later step sees the values the spreadsheet would show."""
    from .formula_cells import work_out_formula_cells

    sheets = [split_sheet(r) for r in raws]
    work_out_formula_cells(sheets)
    return sheets


def column_letter(index: int) -> str:
    """0-based column index to its spreadsheet letters: 0 -> A, 27 -> AB."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


@dataclass
class SheetData:
    """A sheet split into its header, data rows and the rows set aside."""

    name: str
    header_row: int  # 1-based; 0 when the sheet is empty
    headers: list[str]
    rows: list[DataRow] = field(default_factory=list)
    totals_rows: list[DataRow] = field(default_factory=list)
    blank_rows: int = 0
    empty_columns: list[str] = field(default_factory=list)
    truncated: bool = False
    # Spreadsheet column letters ("G") to header, and each header's first formula with how
    # many data rows have one (ADR-32). Formulas are text, never run.
    letters: dict[str, str] = field(default_factory=dict)
    formulas: dict[str, "SheetFormula"] = field(default_factory=dict)

    def column_index(self, header: str) -> int | None:
        wanted = cells.normalize_key(header)
        for i, h in enumerate(self.headers):
            if cells.normalize_key(h) == wanted:
                return i
        return None

    def column(self, index: int) -> list[str]:
        return [r.get(index) for r in self.rows]


def _non_empty(row: list[str]) -> list[str]:
    return [c for c in row if not cells.is_blank(c)]


def _is_texty(value: str) -> bool:
    if cells.parse_number(value, money=True).certainty != cells.Certainty.UNREADABLE:
        return False
    return not cells.looks_like_date(value)


def find_header_row(rows: list[list[str]]) -> int | None:
    """0-based index of the header row, or None for an empty sheet."""
    scan = rows[:HEADER_SCAN_ROWS]
    widths = [len(_non_empty(r)) for r in scan]
    if not widths or max(widths) == 0:
        return None
    widest = max(widths)
    needed = max(1 if widest == 1 else 2, math.ceil(widest * 0.5))
    for i, row in enumerate(scan):
        filled = _non_empty(row)
        if len(filled) < needed:
            continue
        texty = sum(1 for c in filled if _is_texty(c))
        if texty / len(filled) >= 0.7:
            return i
    return next(i for i, w in enumerate(widths) if w)


def _unique_headers(raw: list[str], width: int) -> list[str]:
    headers: list[str] = []
    seen: dict[str, int] = {}
    for i in range(width):
        label = cells.clean_text(raw[i] if i < len(raw) else "") or f"Column {i + 1}"
        key = label.casefold()
        if key in seen:
            seen[key] += 1
            label = f"{label} ({seen[key]})"
        else:
            seen[key] = 1
        headers.append(label)
    return headers


def is_totals_row(row: list[str]) -> bool:
    filled = _non_empty(row)
    return bool(filled) and any(_TOTALS_RE.match(cells.clean_text(c)) for c in filled[:2])


def split_sheet(raw: RawSheet) -> SheetData:
    header_index = find_header_row(raw.rows)
    if header_index is None:
        return SheetData(name=raw.name, header_row=0, headers=[], truncated=raw.truncated)
    width = max(len(r) for r in raw.rows)
    headers = _unique_headers(raw.rows[header_index], width)
    sheet = SheetData(
        name=raw.name, header_row=header_index + 1, headers=headers, truncated=raw.truncated
    )
    sheet.letters = {column_letter(i): h for i, h in enumerate(headers)}
    for offset, row in enumerate(raw.rows[header_index + 1 :]):
        number = header_index + 2 + offset
        padded = [*row, *([""] * (width - len(row)))]
        if not _non_empty(padded):
            sheet.blank_rows += 1
        elif is_totals_row(padded):
            sheet.totals_rows.append(DataRow(number, padded))
        else:
            sheet.rows.append(DataRow(number, padded))
    # A column's formula is the one on its data rows: a TOTAL row's =SUM(H4:H123) is not
    # how each row is worked out, and a column with no other formula has none.
    totals = {r.number for r in sheet.totals_rows}
    for c, samples in raw.formulas.items():
        data = [(r, text) for r, text in samples if r > header_index and r + 1 not in totals]
        if c < len(headers) and data:
            r, text = data[0]
            per_row = {row + 1: t for row, t in data}
            shapes = {formula_shape(t, row) for row, t in per_row.items()}
            sheet.formulas[headers[c]] = SheetFormula(
                text, r + 1, len(data), per_row, len(shapes) > 1
            )

    # Drop columns with neither a real header nor any values.
    keep = [
        i
        for i, h in enumerate(headers)
        if not h.startswith("Column ") or any(not cells.is_blank(r.get(i)) for r in sheet.rows)
    ]
    if len(keep) < len(headers):
        sheet.empty_columns = [h for i, h in enumerate(headers) if i not in keep]
        sheet.headers = [headers[i] for i in keep]
        for r in [*sheet.rows, *sheet.totals_rows]:
            r.cells = [r.cells[i] for i in keep]
    return sheet


def _share(values: list[str], test) -> float:
    if not values:
        return 0.0
    return round(sum(1 for v in values if test(v)) / len(values), 2)


def _readable(result: cells.Parsed) -> bool:
    return result.certainty in (cells.Certainty.CERTAIN, cells.Certainty.SUGGESTED)


def _truncate(text: str) -> str:
    text = cells.clean_text(text)
    return text if len(text) <= MAX_SAMPLE_LENGTH else text[: MAX_SAMPLE_LENGTH - 1] + "…"


def profile_column(header: str, index: int, values: list[str]) -> dict[str, Any]:
    filled = [v for v in values if not cells.is_blank(v)]
    distinct: dict[str, str] = {}
    for v in filled:
        distinct.setdefault(cells.normalize_key(v), v)
    date_share = _share(filled, cells.looks_like_date)
    convention = cells.detect_date_convention(filled) if date_share >= 0.5 else None
    has_currency = any(re.search(r"₦|\bngn\b|^n\s?\d|naira", v, re.IGNORECASE) for v in filled)
    return {
        "name": header,
        "index": index,
        "filled": len(filled),
        "empty_share": round(1 - len(filled) / len(values), 2) if values else 1.0,
        "distinct": len(distinct),
        "samples": [_truncate(v) for v in list(distinct.values())[:SAMPLE_VALUES]],
        "fits": {
            "integer": _share(filled, lambda v: cells.parse_integer(v).ok),
            "decimal": _share(filled, lambda v: _readable(cells.parse_number(v))),
            "money": _share(filled, lambda v: _readable(cells.parse_number(v, money=True))),
            "date": date_share,
            "boolean": _share(filled, lambda v: cells.parse_boolean(v).ok),
        },
        "has_currency_symbol": has_currency,
        "date_order": convention.order.value if convention and convention.order else None,
        "date_order_ambiguous": bool(
            convention and (convention.ambiguous or convention.conflicting)
        ),
        "formula_like": sum(1 for v in filled if cells.looks_like_formula(v)),
    }


def profile_sheet(sheet: SheetData) -> dict[str, Any]:
    problems: list[dict[str, str]] = []
    if not sheet.headers or not sheet.rows:
        problems.append({"code": "empty_sheet", "message": "This sheet has no rows of data."})
    elif sheet.header_row > 1:
        problems.append(
            {
                "code": "header_not_first_row",
                "message": f"The column names are on row {sheet.header_row}, not row 1. "
                "We'll start reading from there.",
            }
        )
    if sheet.totals_rows:
        rows = ", ".join(str(r.number) for r in sheet.totals_rows[:5])
        problems.append(
            {
                "code": "totals_rows",
                "message": f"Row(s) {rows} look like totals. We'll use them to check our "
                "numbers instead of importing them.",
            }
        )
    if sheet.truncated:
        problems.append(
            {"code": "too_many_rows", "message": "Only the first 50,000 rows will be read."}
        )
    return {
        "name": sheet.name,
        "header_row": sheet.header_row,
        "row_count": len(sheet.rows),
        "column_count": len(sheet.headers),
        "columns": [profile_column(h, i, sheet.column(i)) for i, h in enumerate(sheet.headers)],
        "preview": [[_truncate(c) for c in r.cells] for r in sheet.rows[:PREVIEW_ROWS]],
        "totals_rows": [r.number for r in sheet.totals_rows],
        "blank_rows": sheet.blank_rows,
        "empty_columns": sheet.empty_columns,
        "problems": problems,
    }
