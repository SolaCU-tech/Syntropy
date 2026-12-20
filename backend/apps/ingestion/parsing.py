"""Read uploaded CSV and XLSX files into sheets of text cells (spec section 7, step 2).

Values stay strings until profiling types them (engineering conventions). XLSX is read with
openpyxl in read-only mode with cached values, so formulas are never evaluated by us; the
formula text is kept too (never run), so the design can turn it into a worked-out field
rule (ADR-32). CSV gets encoding and delimiter detection. Nothing here touches the
database or the network.
"""

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from zipfile import BadZipFile

MAX_ROWS_PER_SHEET = 50_000
MAX_COLUMNS = 200
MAX_CELL_LENGTH = 2_000


class UnreadableFile(Exception):
    """The file can't be read as the type it claims to be."""


MAX_FORMULA_LENGTH = 1_000


@dataclass
class RawSheet:
    name: str
    rows: list[list[str]] = field(default_factory=list)
    truncated: bool = False  # more rows than MAX_ROWS_PER_SHEET
    # Formula text per column (0-based): every (row index, formula) found, and how many
    # cells in the column hold a formula. Read as text and worked out by Syntropy's own
    # rule language (apps.ingestion.formula_cells); never run by a spreadsheet engine.
    formulas: dict[int, list[tuple[int, str]]] = field(default_factory=dict)
    formula_counts: dict[int, int] = field(default_factory=dict)
    # A separate list found beside the sheet's main table (profiling.split_blocks): the
    # sheet it came from, its first column (0-based, so column letters stay the file's own),
    # and whether it has no header row of its own.
    part_of: str | None = None
    first_col: int = 0
    headerless: bool = False


def file_kind(filename: str) -> str | None:
    lower = filename.lower()
    if lower.endswith(".csv"):
        return "csv"
    if lower.endswith(".xlsx"):
        return "xlsx"
    return None


def read_file(filename: str, data: bytes) -> list[RawSheet]:
    kind = file_kind(filename)
    if kind == "csv":
        return [read_csv(data, name=_stem(filename))]
    if kind == "xlsx":
        return read_xlsx(data)
    raise UnreadableFile("Only CSV and Excel (.xlsx) files are supported.")


def _stem(filename: str) -> str:
    base = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return base.rsplit(".", 1)[0] or "Sheet1"


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def read_csv(data: bytes, *, name: str = "Sheet1") -> RawSheet:
    if b"\x00" in data[:4096]:
        raise UnreadableFile("This doesn't look like a text CSV file.")
    text = _decode(data)
    sample = text[:16_384]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    sheet = RawSheet(name=name)
    reader = csv.reader(io.StringIO(text, newline=""), dialect)
    try:
        for row in reader:
            if len(sheet.rows) >= MAX_ROWS_PER_SHEET:
                sheet.truncated = True
                break
            sheet.rows.append([_cell_text(c) for c in row[:MAX_COLUMNS]])
    except csv.Error as exc:
        raise UnreadableFile(f"The CSV file is malformed: {exc}") from exc
    return sheet


def read_xlsx(data: bytes) -> list[RawSheet]:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (BadZipFile, KeyError, ValueError, OSError) as exc:
        raise UnreadableFile("This doesn't look like an Excel (.xlsx) file.") from exc
    sheets: list[RawSheet] = []
    try:
        for ws in workbook.worksheets:
            sheet = RawSheet(name=str(ws.title))
            for row in ws.iter_rows(values_only=True):
                if len(sheet.rows) >= MAX_ROWS_PER_SHEET:
                    sheet.truncated = True
                    break
                sheet.rows.append([_cell_text(v) for v in row[:MAX_COLUMNS]])
            sheets.append(sheet)
    finally:
        workbook.close()
    _read_formulas(data, sheets)
    return sheets


def _read_formulas(data: bytes, sheets: list[RawSheet]) -> None:
    """Keep each column's formula text (ADR-32). A second, formula-only read; best effort."""
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    except (BadZipFile, KeyError, ValueError, OSError):
        return
    try:
        by_name = {s.name: s for s in sheets}
        for ws in workbook.worksheets:
            sheet = by_name.get(str(ws.title))
            if sheet is None:
                continue
            for r, row in enumerate(ws.iter_rows(values_only=True)):
                if r >= MAX_ROWS_PER_SHEET:
                    break
                for c, value in enumerate(row[:MAX_COLUMNS]):
                    if not (isinstance(value, str) and value.startswith("=")):
                        continue
                    sheet.formula_counts[c] = sheet.formula_counts.get(c, 0) + 1
                    sheet.formulas.setdefault(c, []).append((r, value[:MAX_FORMULA_LENGTH]))
    except Exception:  # noqa: BLE001 - formulas are a bonus; the values were read above
        return
    finally:
        workbook.close()


def _cell_text(value: object) -> str:
    """Turn any cell into text without float artefacts (1200.0 -> "1200")."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        d = Decimal(repr(value))
        if d == d.to_integral_value():
            return str(d.quantize(Decimal(1)))
        return format(d.normalize(), "f")
    if isinstance(value, datetime):
        if value.time() == time(0, 0):
            return value.date().isoformat()
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    return text[:MAX_CELL_LENGTH]
