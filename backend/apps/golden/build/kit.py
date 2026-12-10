"""Tools for writing a golden case: the recorded design and the expected answers.

Nothing here imports Syntropy's own pipeline. Expected values come from the spreadsheet
itself: LibreOffice recalculates every formula (``recalculate``), and plain Python adds up
the results. The recorded design (``proposal.json``) is what a careful model would answer
after seeing the sheets: ``draft_table`` guesses each field from the column's values the way
the model sees them (six sample values per column), and each case corrects the guesses by
hand (links, titles, unique marks, which columns to leave out).

Run a case's builder from ``backend/`` with ``python -m apps.golden.build.<case>``. It needs
LibreOffice (``soffice``) on the PATH; CI never runs the builders, only the committed files.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
import tempfile
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

CASES = Path(__file__).resolve().parent.parent / "cases"
# Held-out cases (ADR-34): scored at the end of each phase, never used to tune anything.
HOLDOUT = Path(__file__).resolve().parent.parent / "holdout"
SAMPLES = 6  # sample values per column the design step sees (apps.ingestion.profiling)

MONEY_WORDS = re.compile(
    r"ngn|cost|price|revenue|spend|value|budget|payout|fee|amount|balance|paid|limit|"
    r"wage|salary|sales_ngn|collected|outstanding|total_ngn|deposit|charge|bill|rate_ngn",
    re.I,
)


# --- Reading spreadsheets ------------------------------------------------------------------


def recalculate(path: Path) -> Path:
    """A copy of the workbook with every formula worked out by LibreOffice."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise SystemExit("LibreOffice (soffice) is needed to build the expected answers.")
    out = Path(tempfile.mkdtemp(prefix="golden-recalc-"))
    subprocess.run(
        [soffice, "--headless", "--calc", "--convert-to", "xlsx", "--outdir", str(out), str(path)],
        check=True,
        capture_output=True,
        timeout=300,
    )
    return out / path.name


def sheet_rows(path: Path, sheet: str, *, values: bool = True) -> list[dict[str, Any]]:
    """Every data row of a sheet whose header is on row 1, as {header: value}."""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=values)
    rows = list(wb[sheet].iter_rows(values_only=True))
    headers = [str(h).strip() if h is not None else "" for h in rows[0]]
    out = []
    for row in rows[1:]:
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in row):
            continue
        out.append({h: v for h, v in zip(headers, row, strict=False) if h})
    return out


def csv_rows(path: Path) -> list[dict[str, Any]]:
    import csv

    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


# --- Values as the checks compare them -----------------------------------------------------


def money(value: Any) -> str:
    """A money amount as Syntropy stores it: a decimal string with 2 places."""
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def plain(value: Any) -> Any:
    """A spreadsheet value as JSON: dates as YYYY-MM-DD, whole floats as ints."""
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, float):
        return float(repr(value))
    return value


# --- Drafting the recorded design ----------------------------------------------------------


def label_of(header: str) -> str:
    words = re.sub(r"_NGN$|_Pct$", lambda m: " pct" if "Pct" in m.group() else "", header)
    words = words.replace("_", " ").strip()
    return words[:1].upper() + words[1:].lower()


def _kind(header: str, values: list[Any]) -> str:
    filled = [v for v in values if v not in (None, "")]
    if not filled:
        return "text"
    if all(isinstance(v, dt.datetime | dt.date) for v in filled):
        return "date"
    if all(isinstance(v, bool) for v in filled):
        return "boolean"
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in filled):
        if MONEY_WORDS.search(header) and not re.search(r"pct|rate|score|days|count", header, re.I):
            return "money"
        if all(float(v).is_integer() for v in filled):
            return "integer"
        return "decimal"
    return "text"


def draft_table(
    label: str,
    file: str,
    sheet: str,
    rows: list[dict[str, Any]],
    overrides: dict[str, dict[str, Any] | None] | None = None,
    *,
    one_record_per: str = "row",
    icon: str | None = None,
    description: str | None = None,
    enum_max: int = 12,
) -> dict[str, Any]:
    """A proposed table with one field per column, guessed from the values; ``overrides``
    (by header) replace any key of a field, and ``None`` leaves the column out."""
    overrides = overrides or {}
    headers = [h for h in (rows[0] if rows else {}) if h != "#row"]
    fields = []
    for header in headers:
        if header in overrides and overrides[header] is None:
            continue
        values = [r.get(header) for r in rows]
        kind = _kind(header, values)
        distinct: list[Any] = []
        for v in values:
            if v not in (None, "") and v not in distinct:
                distinct.append(v)
        field: dict[str, Any] = {
            "label": label_of(header),
            "kind": kind,
            "source_column": header,
            "required": False,
            "unique": False,
            "role": None,
        }
        if (
            kind == "text"
            and all(isinstance(v, str) for v in distinct)
            and 1 < len(distinct) <= enum_max
            and len(distinct) < len(values) / 2
        ):
            field["kind"] = "enum"
            field["options"] = [str(v) for v in distinct[:SAMPLES]]
            field["role"] = "status" if re.search(r"status", header, re.I) else None
        if field["kind"] == "money":
            field["role"] = "money"
        if field["kind"] == "date":
            field["role"] = "date"
        field.update(overrides.get(header) or {})
        fields.append({k: v for k, v in field.items() if v is not None or k in _REQUIRED_KEYS})
    table: dict[str, Any] = {
        "label": label,
        "source_file": file,
        "source_sheet": sheet,
        "one_record_per": one_record_per,
        "fields": fields,
    }
    if icon:
        table["icon"] = icon
    if description:
        table["description"] = description
    return table


_REQUIRED_KEYS = {"label", "kind", "source_column", "required", "unique", "role"}


def title(**extra: Any) -> dict[str, Any]:
    return {"kind": "text", "role": "title", "required": True, **extra}


def key(**extra: Any) -> dict[str, Any]:
    """A unique identifier column (code, number, reference)."""
    return {"kind": "text", "unique": True, "required": True, **extra}


def link(to: str, sentence: str, **extra: Any) -> dict[str, Any]:
    return {"kind": "link", "links_to": to, "link_sentence": sentence, **extra}


def proposal(summary: str, tables: list[dict[str, Any]], *, confidence: float = 0.9):
    return {
        "abstain": False,
        "business_summary": summary,
        "confidence": confidence,
        "assumptions": [],
        "tables": tables,
    }


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=1, ensure_ascii=False, default=_json_default)
    path.write_text(text + "\n", encoding="utf-8")


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    raise TypeError(f"{type(value).__name__} isn't JSON")


# --- Adding up the spreadsheet's own values ------------------------------------------------


def total(rows: list[dict[str, Any]], column: str, keep=lambda r: True) -> str:
    return money(sum(Decimal(str(r[column] or 0)) for r in rows if keep(r)))


def grouped(
    rows: list[dict[str, Any]],
    by,
    column: str | None,
    keep=lambda r: True,
    *,
    top: int | None = None,
    agg: str = "sum",
) -> list[list[Any]]:
    """[[group, value], ...] like a report: biggest first when ``top`` is given (a tie at
    the cut-off is an error, so the expected order is never a coin toss), else by group."""
    sums: dict[Any, Decimal] = {}
    for r in rows:
        if not keep(r):
            continue
        g = by(r) if callable(by) else r[by]
        g = plain(g)
        value = Decimal(1) if agg == "count" else Decimal(str(r[column] or 0))
        sums[g] = sums.get(g, Decimal(0)) + value
    if top:
        ordered = sorted(sums.items(), key=lambda kv: -kv[1])
        values = [v for _, v in ordered]
        if len(values) > top and values[top - 1] == values[top]:
            raise SystemExit(f"A tie at the top-{top} cut-off: {ordered[top - 1 : top + 1]}")
        cut = ordered[:top]
    else:
        cut = sorted(sums.items(), key=lambda kv: str(kv[0]))
    return [[g, money(v) if agg == "sum" else int(v)] for g, v in cut]


def month(value: Any) -> str:
    d = value.date() if isinstance(value, dt.datetime) else value
    return d.replace(day=1).isoformat()


# --- Writing new workbooks -----------------------------------------------------------------


def write_workbook(path: Path, sheets: dict[str, dict[str, Any]]) -> Path:
    """Write a workbook: each sheet is {"above": [rows before the header], "headers": [...],
    "rows": [[...]], "below": [rows after the data, such as a totals row],
    "text": [headers kept as text cells]}. Strings starting with "=" are formulas, written
    without results (openpyxl never calculates); ``recalculate`` adds the results."""
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for name, spec in sheets.items():
        ws = wb.create_sheet(name)
        for row in spec.get("above", []):
            ws.append(row)
        ws.append(spec["headers"])
        text_cols = {spec["headers"].index(h) + 1 for h in spec.get("text", [])}
        for row in spec["rows"]:
            ws.append(row)
            if text_cols:
                for c in text_cols:
                    ws.cell(row=ws.max_row, column=c).number_format = "@"
        for row in spec.get("below", []):
            ws.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def rows_of(headers: list[str], rows: list[list[Any]]) -> list[dict[str, Any]]:
    return [dict(zip(headers, r, strict=True)) for r in rows]


def same_as_spreadsheet(
    python: list[dict[str, Any]], recalculated: list[dict[str, Any]], what: str
):
    """Fail the build if the values worked out in Python differ from LibreOffice's."""
    if len(python) != len(recalculated):
        raise SystemExit(f"{what}: {len(python)} rows in Python, {len(recalculated)} in the file")
    for i, (a, b) in enumerate(zip(python, recalculated, strict=True)):
        for col, want in a.items():
            got = b.get(col)
            if isinstance(want, int | float | Decimal) and not isinstance(want, bool):
                if got is None or abs(Decimal(str(want)) - Decimal(str(got))) > Decimal("0.005"):
                    raise SystemExit(f"{what} row {i + 2} {col}: Python {want}, LibreOffice {got}")
            elif isinstance(want, dt.date) and isinstance(got, str):
                if dt.datetime.strptime(got, "%d/%m/%Y").date() != want:
                    raise SystemExit(f"{what} row {i + 2} {col}: Python {want}, file text {got!r}")
            elif plain(want) != plain(got) and str(want).strip() != str(got).strip():
                raise SystemExit(f"{what} row {i + 2} {col}: Python {want!r}, LibreOffice {got!r}")


def sheet_rows_at(path: Path, sheet: str, header_row: int, count: int) -> list[dict[str, Any]]:
    """``count`` data rows under the header on ``header_row`` (1-based)."""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    rows = list(wb[sheet].iter_rows(values_only=True))
    headers = [str(h).strip() if h is not None else "" for h in rows[header_row - 1]]
    return [
        {h: v for h, v in zip(headers, row, strict=False) if h}
        for row in rows[header_row : header_row + count]
    ]
