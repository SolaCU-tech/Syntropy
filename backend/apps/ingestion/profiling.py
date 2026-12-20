"""Deterministic profiling of uploaded sheets (spec section 7, step 2; section 16, step 4).

Finds the header row (it isn't always row 1), drops blank spacer rows, sets totals rows
aside (labelled ones, and unlabelled rows that only add up the rows above), reads a separate
list kept beside the main table as a sheet of its own, and describes each column: how full
it is, how many distinct values it has, sample values, and which logical types its values
fit. The profile is what the AI sees instead of
the whole file, and what the onboarding file card shows.
"""

import math
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from . import cells
from .parsing import RawSheet

HEADER_SCAN_ROWS = 15
PREVIEW_ROWS = 5
SAMPLE_VALUES = 6
MAX_SAMPLE_LENGTH = 80

_TOTALS_RE = re.compile(r"^(grand\s*)?(sub\s*)?totals?\b|^sum\b", re.IGNORECASE)
# A cell that adds up (or averages, counts...) a range of its own column: =SUM(C2:C17).
_AGGREGATE_RE = re.compile(
    r"^=\s*(?:SUM|SUBTOTAL\s*\(\s*\d+\s*,|AGGREGATE\s*\(\s*\d+\s*,\s*\d+\s*,|AVERAGE|COUNTA?|"
    r"MIN|MAX)\s*\(?\s*\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)\s*\)\s*\)?\s*$",
    re.IGNORECASE,
)
# Unlabelled rows recognised by their numbers alone add up at least this many rows above.
MIN_ROWS_ADDED_UP = 3


@dataclass
class DataRow:
    number: int  # 1-based row number in the source sheet, for provenance
    cells: list[str]
    # For a totals row that adds up only some rows (a subtotal): the first and last sheet
    # rows it covers. None for a row that totals the whole column.
    covers: tuple[int, int] | None = None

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

    sheets = [split_sheet(r) for raw in raws for r in split_blocks(raw)]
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
    # Set for a separate list found beside another sheet's main table: that sheet's name.
    part_of: str | None = None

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


def _unique_headers(raw: list[str], width: int, first_col: int = 0) -> list[str]:
    headers: list[str] = []
    seen: dict[str, int] = {}
    for i in range(width):
        label = cells.clean_text(raw[i] if i < len(raw) else "") or f"Column {first_col + i + 1}"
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


def _letter_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


def _block_runs(raw: RawSheet, width: int) -> list[tuple[int, int]]:
    """Runs of columns with anything in them, split by columns empty on every row."""
    used = [any(c < len(r) and not cells.is_blank(r[c]) for r in raw.rows) for c in range(width)]
    runs: list[tuple[int, int]] = []
    start = None
    for c, u in enumerate([*used, False]):
        if u and start is None:
            start = c
        elif not u and start is not None:
            runs.append((start, c - 1))
            start = None
    return runs


def split_blocks(raw: RawSheet) -> list[RawSheet]:
    """A sheet's main table, plus any separate list kept beside it as a sheet of its own.

    A block of columns set apart from the main table by columns that are empty on every row
    is a separate list when it has no header of its own on the header row, or when its rows
    don't line up with the main table's (most of its filled rows are empty in the main table,
    or the other way round). A spacer column inside one table (headers on both sides, the
    same rows filled) keeps the table whole. The list is named after the sheet and its
    columns, e.g. "Sheet1 (columns I-J)", and its rows keep their sheet row numbers. Nothing here
    knows any business words."""
    if raw.part_of is not None or not raw.rows:
        return [raw]
    width = max(len(r) for r in raw.rows)
    runs = _block_runs(raw, width)
    header_index = find_header_row(raw.rows)
    if len(runs) < 2 or header_index is None:
        return [raw]
    header = raw.rows[header_index]

    def headers_in(run: tuple[int, int]) -> int:
        return sum(1 for c in range(run[0], run[1] + 1) if c < len(header) and header[c].strip())

    def filled(run: tuple[int, int]) -> set[int]:
        return {
            i
            for i, r in enumerate(raw.rows[header_index + 1 :])
            if any(c < len(r) and not cells.is_blank(r[c]) for c in range(run[0], run[1] + 1))
        }

    main = max(runs, key=lambda run: (headers_in(run), -run[0]))
    main_rows = filled(main)
    apart = []
    for run in runs:
        if run == main:
            continue
        rows = filled(run)
        if not rows:
            continue
        shared = len(rows & main_rows) / min(len(rows), len(main_rows) or 1)
        if headers_in(run) == 0 or shared < 0.5:
            apart.append(run)
    if not apart:
        return [raw]
    out = [replace(raw, rows=[list(r) for r in raw.rows], formulas=dict(raw.formulas))]
    for lo, hi in apart:
        rows = [r[lo : hi + 1] for r in raw.rows]
        part = RawSheet(
            name=f"{raw.name} (columns {column_letter(lo)}-{column_letter(hi)})",
            rows=[[*r, *([""] * (hi - lo + 1 - len(r)))] for r in rows],
            truncated=raw.truncated,
            formulas={c - lo: v for c, v in raw.formulas.items() if lo <= c <= hi},
            formula_counts={c - lo: v for c, v in raw.formula_counts.items() if lo <= c <= hi},
            part_of=raw.name,
            first_col=lo,
            headerless=headers_in((lo, hi)) == 0,
        )
        out.append(part)
        # The main table no longer has these columns' cells (they become empty columns,
        # dropped as usual), so its column letters stay the file's own.
        for r in out[0].rows:
            for c in range(lo, min(hi + 1, len(r))):
                r[c] = ""
        for c in range(lo, hi + 1):
            out[0].formulas.pop(c, None)
    return out


def _part_header_index(raw: RawSheet) -> int | None:
    """Header row of a separate list. One with cells on the sheet's header row is read like
    any sheet. One without has its own header when its first filled row is all words and the
    next is not; otherwise it has none, and its columns get plain "Column N" names."""
    if not raw.headerless:
        return find_header_row(raw.rows)
    filled = [i for i, r in enumerate(raw.rows) if _non_empty(r)]
    if not filled:
        return None
    first = filled[0]
    words = all(_is_texty(c) for c in _non_empty(raw.rows[first]))
    following = _non_empty(raw.rows[filled[1]]) if len(filled) > 1 else []
    if words and following and not all(_is_texty(c) for c in following):
        return first
    return first - 1  # the blank row above it: no header


def _number(text: str) -> Decimal | None:
    parsed = cells.parse_number(text, money=True)
    if parsed.certainty != cells.Certainty.CERTAIN or parsed.value is None:
        return None
    return Decimal(parsed.value)


def _aggregate_cover(
    raw: RawSheet, index: int, row: list[str], first_col: int, header_index: int
) -> tuple[int, int] | None:
    """The sheet rows an unlabelled row adds up, when every filled cell on it is a formula
    adding up a range of its own column (=SUM(C23:C39)), from rows above it."""
    filled = [c for c, v in enumerate(row) if not cells.is_blank(v)]
    if not filled:
        return None
    formulas = {c: text for c, samples in raw.formulas.items() for r, text in samples if r == index}
    covers: list[tuple[int, int]] = []
    for c in filled:
        m = _AGGREGATE_RE.match(formulas.get(c, ""))
        if m is None:
            return None
        col_a, lo, col_b, hi = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
        own = column_letter(c + first_col)
        if col_a.upper() != own or col_b.upper() != own:
            return None
        if lo <= header_index or hi >= index + 1:
            return None  # must cover data rows above it
        covers.append((lo, hi))
    return (min(lo for lo, _ in covers), max(hi for _, hi in covers))


def _sum_cover(row: list[str], above: list[DataRow], typical: int) -> tuple[int, int] | None:
    """The sheet rows an unlabelled row adds up, worked out from its numbers alone (a file
    saved without formulas): no words on it, fewer cells filled than a usual row, and every
    number equal to the sum of the same run of rows directly above it (at least
    MIN_ROWS_ADDED_UP of them)."""
    filled = [(c, v) for c, v in enumerate(row) if not cells.is_blank(v)]
    if not filled or len(filled) >= typical or len(above) < MIN_ROWS_ADDED_UP:
        return None
    runs: set[int] | None = None
    for c, v in filled:
        target = _number(v)
        if target is None:
            return None
        total, fits = Decimal(0), set()
        for k, prev in enumerate(reversed(above), start=1):
            value = _number(prev.get(c))
            total += value or 0
            if k >= MIN_ROWS_ADDED_UP and total == target and value is not None:
                fits.add(k)
        runs = fits if runs is None else runs & fits
        if not runs:
            return None
    k = min(runs or {0})
    return (above[-k].number, above[-1].number) if k else None


def split_sheet(raw: RawSheet) -> SheetData:
    part = raw.part_of is not None
    header_index = _part_header_index(raw) if part else find_header_row(raw.rows)
    if header_index is None:
        return SheetData(
            name=raw.name,
            header_row=0,
            headers=[],
            truncated=raw.truncated,
            part_of=raw.part_of,
        )
    width = max(len(r) for r in raw.rows)
    header_cells = raw.rows[header_index] if header_index >= 0 else []
    headers = _unique_headers(header_cells, width, raw.first_col)
    sheet = SheetData(
        name=raw.name,
        header_row=header_index + 1,
        headers=headers,
        truncated=raw.truncated,
        part_of=raw.part_of,
    )
    sheet.letters = {column_letter(raw.first_col + i): h for i, h in enumerate(headers)}
    typical = sorted(len(_non_empty(r)) for r in raw.rows[header_index + 1 :] if _non_empty(r))
    usual = typical[len(typical) // 2] if typical else 0
    for offset, row in enumerate(raw.rows[header_index + 1 :]):
        index = header_index + 1 + offset
        number = index + 1
        padded = [*row, *([""] * (width - len(row)))]
        if not _non_empty(padded):
            sheet.blank_rows += 1
            continue
        if is_totals_row(padded):
            sheet.totals_rows.append(DataRow(number, padded))
            continue
        # An unlabelled row that only adds up rows above it (=SUM(C2:C17) under a column):
        # a total, never a record, and never how each row is worked out.
        since = max((t.number for t in sheet.totals_rows), default=0)
        above = [r for r in sheet.rows if r.number > since]
        cover = _aggregate_cover(raw, index, padded, raw.first_col, header_index)
        if cover is None and not raw.formulas:
            cover = _sum_cover(padded, above, usual)
        if cover is not None:
            sheet.totals_rows.append(DataRow(number, padded, cover))
        else:
            sheet.rows.append(DataRow(number, padded))
    if sheet.rows:
        # A total over every data row is the sheet's total; the others are subtotals.
        first, last = sheet.rows[0].number, sheet.rows[-1].number
        for t in sheet.totals_rows:
            if t.covers is not None and t.covers[0] <= first and t.covers[1] >= last:
                t.covers = None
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
    if sheet.part_of:
        problems.append(
            {
                "code": "separate_list",
                "message": f"These columns sit apart from the main table in {sheet.part_of}, "
                "so we read them as a separate list.",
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
        "part_of": sheet.part_of,
        "problems": problems,
    }
