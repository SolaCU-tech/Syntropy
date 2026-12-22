"""Reading a ledger page (Phase 7, step 3; spec section 7 "Handwriting").

The AI reads the photo: the columns, each row's cells as written ("text") and what they mean
("value"), where on the photo each cell is, how sure it is, which table the rows belong to
and which field each column fills, and any totals written on the page. It never sees record
values from the workspace, only the structure.

Code then checks the reading and never invents a value:

* A cell the AI couldn't read has no value and is flagged *illegible*.
* A cell the AI wasn't sure of is flagged *unsure*.
* A number is taken from what was written, by code (commas, currency signs, "/=", "k" for
  thousands); if that differs from the AI's value, or nothing can be read as a number, the
  cell is flagged.
* A date whose day isn't in what was written is flagged; one with no year written says so.
* The page is read a second time, by the QA model, for the same columns. Rows are matched up
  and every cell the two readings disagree on is flagged, with the other reading kept.
* Each total written on the page is compared with the sum of its column: a total that
  doesn't add up marks the whole column for checking.

Nothing becomes a record until a person has checked the page (step 4).
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from pydantic import BaseModel, Field

from apps.ai.client import UsageSink, ask_json
from apps.ai.providers import ImagePart, JsonRequest
from apps.schema_registry.ssd import SSD, FieldDef, LogicalType

logger = logging.getLogger("syntropy.ledgers")

SURE = 0.8
NUMBER_TYPES = {LogicalType.INTEGER, LogicalType.DECIMAL}
DATE_TYPES = {LogicalType.DATE, LogicalType.DATETIME}


# --- What the AI returns --------------------------------------------------------------------


class Cell(BaseModel):
    text: str = Field(
        description="Exactly what is written, character for character. Empty if blank or "
        "unreadable."
    )
    value: str = Field(
        description="What it means: a plain number (45000.5), a date as YYYY-MM-DD, a choice "
        "key, or the text. Empty when blank or unreadable."
    )
    sure: float = Field(description="0 to 1: how sure you are you read it right.")
    illegible: bool = Field(description="True when something is written but can't be read.")
    box: list[int] = Field(description="[ymin, xmin, ymax, xmax] of the cell, 0 to 1000.")


class Row(BaseModel):
    cells: list[Cell] = Field(description="One per column, in the columns' order.")


class Column(BaseModel):
    heading: str = Field(description="The heading as written, or a short name if none.")
    field: str = Field(description="The id of the field this column fills, or empty.")
    kind: str = Field(
        default="",
        description="When there are no tables yet: number, date or text, from what the column "
        "holds. Otherwise empty.",
    )


class Total(BaseModel):
    column: int = Field(description="Index of the column it totals.")
    label: str
    text: str
    value: str
    box: list[int]


class Reading(BaseModel):
    table: str = Field(description="The id of the table these rows belong to, or empty.")
    columns: list[Column]
    rows: list[Row]
    totals: list[Total] = Field(description="Totals or sums written on the page.")
    notes: str = Field(description="Anything the owner should know about the page.")


SYSTEM = (
    "You read photos of handwritten business ledgers for a small business, carefully and "
    "exactly. Read every row of the table on the page, top to bottom, including crossed-out "
    "rows only if they are still meant to count. For each cell copy exactly what is written "
    "into text, and give what it means in value. Never guess: if a cell can't be read, leave "
    "text and value empty and set illegible; if you are not certain, set sure below 0.8. "
    "Don't add rows for totals, carried-forward lines or headings; put written totals in "
    "totals instead. Dates: use the year written on the page, or the one given; never "
    "invent a day or month. Give each cell's position on the photo as box."
)


def _structure(ssd: SSD | None, table_id: str | None) -> list[dict[str, Any]]:
    if ssd is None:
        return []
    tables = [t for t in ssd.tables if not table_id or t.id == table_id]
    out = []
    for t in tables:
        fields = []
        for f in t.fields:
            if f.computed or f.rule is not None or f.generated is not None:
                continue  # worked out by Syntropy, not written down
            item: dict[str, Any] = {"id": f.id, "label": f.label, "type": f.type.value}
            if f.options:
                item["choices"] = [{"key": o.key, "label": o.label} for o in f.options]
            fields.append(item)
        out.append({"id": t.id, "label": t.label, "fields": fields})
    return out


def ask_reading(
    photo: bytes,
    ssd: SSD | None,
    *,
    workspace,
    table_id: str | None,
    year: int,
    columns: list[str] | None = None,
    purpose: str = "ledger_read",
) -> Reading:
    prompt: dict[str, Any] = {
        "tables": _structure(ssd, table_id),
        "this_year": year,
    }
    if table_id:
        prompt["table"] = table_id
    if columns:
        prompt["columns"] = columns
        prompt["instruction"] = "Read exactly these columns, in this order."
    request = JsonRequest(
        purpose=purpose,
        system=SYSTEM,
        prompt=json.dumps(prompt),
        schema=Reading.model_json_schema(),
        max_output_tokens=16000,
        temperature=0.0,
        images=(ImagePart("image/jpeg", photo),),
    )
    return ask_json(request, Reading, UsageSink(workspace=workspace))


# --- Checks -----------------------------------------------------------------------------------

_CURRENCY = re.compile(r"(?i)^(₦|n|ngn|naira|#|\$|£|€|ghs|gh₵|ksh)\s*|\s*(naira|ngn)$")


def number_from(text: str) -> Decimal | None:
    """A number from what was written, as an owner writes it: 45,000 / ₦45,000.00 / 45000/=
    / 45,000/- / 4.5k. None if it isn't one."""
    t = text.strip().replace(" ", "")
    t = re.sub(r"(/=|/-|=/|-/|=)$", "", t)
    t = _CURRENCY.sub("", t)
    multiplier = Decimal(1)
    if re.fullmatch(r"[\d.,]+[kK]", t):
        multiplier, t = Decimal(1000), t[:-1]
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", t):
        t = t.replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", t):
        return None
    try:
        return Decimal(t) * multiplier
    except InvalidOperation:  # pragma: no cover - the pattern rules it out
        return None


def _decimal(value: str) -> Decimal | None:
    try:
        return Decimal(value.replace(",", "").strip()) if value.strip() else None
    except InvalidOperation:
        return None


def _as_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


@dataclass
class Col:
    key: str
    heading: str
    field: FieldDef | None
    forced: str | None = None  # the evaluation names each column's kind itself

    @property
    def kind(self) -> str:
        if self.forced:
            return self.forced
        f = self.field
        if f is None:
            return "text"
        if f.type in NUMBER_TYPES:
            return "number"
        if f.type in DATE_TYPES:
            return "date"
        if f.type == LogicalType.ENUM:
            return "choice"
        if f.type == LogicalType.REFERENCE:
            return "link"
        if f.type == LogicalType.BOOLEAN:
            return "yes_no"
        return "text"


def read_kind(kind: str) -> str | None:
    kind = (kind or "").strip().lower()
    return kind if kind in ("number", "date") else None


def check_cell_value(col: Col, value: str) -> tuple[str | None, str | None]:
    """A value the person typed: (the value to keep, or a problem to show)."""
    if not value:
        return None, None
    if col.kind == "number":
        n = number_from(value)
        return (format(n.normalize(), "f"), None) if n is not None else (None, "Type a number.")
    if col.kind == "date":
        d = _as_date(value)
        return (d.isoformat(), None) if d else (None, "Type a date as YYYY-MM-DD.")
    if col.kind == "choice" and col.field is not None:
        for o in col.field.options or []:
            if value in (o.key, o.label) or value.lower() == o.label.lower():
                return o.key, None
        return None, "Pick one of the choices."
    return value, None


def _box(b: list[int]) -> list[int] | None:
    if len(b) != 4 or not all(0 <= v <= 1000 for v in b):
        return None
    return b


def check_cell(col: Col, cell: Cell) -> dict[str, Any]:
    """The cell as stored: what was written, its value (or None) and its flags."""
    flags: list[str] = []
    notes: list[str] = []
    value: str | None = cell.value.strip() or None
    text = cell.text.strip()
    if cell.illegible:
        flags.append("illegible")
        value = None
    elif not text:
        value = None
    if value is not None and cell.sure < SURE:
        flags.append("unsure")
    if value is not None and col.kind == "number":
        written = number_from(text)
        given = _decimal(value)
        if written is None:
            flags.append("not_a_number")
            notes.append("What's written doesn't read as a number.")
            value = None
        else:
            if given is None or given != written:
                flags.append("check")
                notes.append(f"The AI read it as {value}; what's written says {written}.")
            value = format(written.normalize(), "f")
    elif value is not None and col.kind == "date":
        d = _as_date(value)
        if d is None:
            flags.append("check")
            notes.append("This doesn't read as a date.")
            value = None
        else:
            value = d.isoformat()
            numbers = [int(n) for n in re.findall(r"\d+", text)]
            months = {
                "jan",
                "feb",
                "mar",
                "apr",
                "may",
                "jun",
                "jul",
                "aug",
                "sep",
                "oct",
                "nov",
                "dec",
            }
            month_word = any(m in text.lower() for m in months)
            if d.day not in numbers:
                flags.append("check")
                notes.append("The day isn't in what's written.")
            elif not month_word and d.month not in numbers:
                flags.append("check")
                notes.append("The month isn't in what's written.")
            if not any(n == d.year or n == d.year % 100 for n in numbers if n != d.day):
                notes.append(f"No year is written; {d.year} is assumed.")
    elif value is not None and col.kind == "choice" and col.field is not None:
        keys = {o.key for o in col.field.options or []}
        if value not in keys:
            match = next(
                (o.key for o in col.field.options or [] if o.label.lower() == value.lower()), None
            )
            if match is None:
                flags.append("check")
                notes.append("This isn't one of the choices.")
            value = match
    return {
        "text": text,
        "value": value,
        "sure": round(max(0.0, min(1.0, cell.sure)), 2),
        "box": _box(cell.box),
        "flags": flags,
        "notes": notes,
    }


_BLANK = Cell(text="", value="", sure=1, illegible=False, box=[])


def align(a: list[tuple[str, ...]], b: list[tuple[str, ...]]) -> dict[int, int]:
    """Match rows of two readings: identical runs first, then, where they differ, rows that
    share at least half their cells, in order (a misread amount doesn't unmatch a row)."""
    matched: dict[int, int] = {}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            matched.update({i1 + k: j1 + k for k in range(i2 - i1)})
        elif tag == "replace":
            j = j1
            for i in range(i1, i2):
                for jj in range(j, j2):
                    shared = sum(x == y and x != "" for x, y in zip(a[i], b[jj], strict=False))
                    if shared * 2 >= max(len(a[i]), 1):
                        matched[i] = jj
                        j = jj + 1
                        break
    return matched


def compare(first: list[dict[str, Any]], second: Reading, cols: list[Col]) -> int:
    """Flag what the second reading disagrees with. Returns how many cells differ."""
    checked_second = [
        [check_cell(cols[i], c) for i, c in enumerate(r.cells[: len(cols)])] for r in second.rows
    ]
    a = [tuple(str(c["value"] or "") for c in row["cells"].values()) for row in first]
    b = [tuple(str(c["value"] or "") for c in row) for row in checked_second]
    matched = align(a, b)
    differ = 0
    for i, row in enumerate(first):
        j = matched.get(i)
        if j is None:
            row["flags"].append("second_missed")
            differ += 1
            continue
        other = checked_second[j]
        for n, col in enumerate(cols):
            if n >= len(other):
                break
            cell = row["cells"][col.key]
            theirs = other[n]["value"]
            if (cell["value"] or None) != (theirs or None):
                cell["flags"].append("readings_differ")
                cell["second"] = theirs
                differ += 1
    # Rows only the second reading saw are added where they belong, flagged, so a row the
    # first reading skipped isn't lost.
    seen = set(matched.values())
    by_second = {j: i for i, j in matched.items()}
    inserts: list[tuple[int, dict[str, Any]]] = []
    for j, other in enumerate(checked_second):
        if j in seen:
            continue
        before = max((by_second[k] for k in by_second if k < j), default=-1)
        cells = {col.key: other[n] for n, col in enumerate(cols) if n < len(other)}
        for col in cols:
            cells.setdefault(col.key, check_cell(col, _BLANK))
        inserts.append((before + 1, {"cells": cells, "flags": ["only_second"]}))
        differ += 1
    for offset, (at, row) in enumerate(inserts):
        first.insert(at + offset, row)
    return differ


def check_totals(reading: Reading, rows: list[dict[str, Any]], cols: list[Col]) -> list[dict]:
    out = []
    for t in reading.totals:
        if not 0 <= t.column < len(cols):
            continue
        col = cols[t.column]
        written = number_from(t.text)
        values = [row["cells"][col.key]["value"] for row in rows]
        missing = sum(1 for v in values if v is None)
        total = sum((Decimal(v) for v in values if v is not None), Decimal(0))
        status = (
            "unreadable"
            if written is None
            else "incomplete"
            if missing
            else "matches"
            if total == written
            else "differs"
        )
        out.append(
            {
                "column": col.key,
                "label": t.label,
                "text": t.text,
                "written": str(written) if written is not None else None,
                "sum": str(total),
                "status": status,
                "box": _box(t.box),
            }
        )
    return out


def build(
    first: Reading,
    second: Reading | None,
    ssd: SSD | None,
    table_id: str | None,
    *,
    kinds: list[str] | None = None,
) -> dict:
    """Turn the AI's readings into the checked page that is stored and shown."""
    wanted = table_id or first.table
    table = ssd.table_by_id(wanted) if ssd is not None and wanted else None
    cols: list[Col] = []
    used: set[str] = set()
    for n, c in enumerate(first.columns):
        f = table.field_by_id(c.field) if table is not None and c.field else None
        if f is not None and f.id in used:
            f = None  # two columns can't fill one field
        if f is not None:
            used.add(f.id)
        forced = kinds[n] if kinds is not None and n < len(kinds) else None
        if forced is None and ssd is None:
            forced = read_kind(c.kind)
        cols.append(Col(f"c{n}", c.heading.strip() or f"Column {n + 1}", f, forced))
    rows = []
    for r in first.rows:
        cells = {}
        for n, col in enumerate(cols):
            cell = (
                r.cells[n]
                if n < len(r.cells)
                else Cell(text="", value="", sure=1, illegible=False, box=[])
            )
            cells[col.key] = check_cell(col, cell)
        if all(not c["text"] and not c["flags"] for c in cells.values()):
            continue  # an empty line
        rows.append({"cells": cells, "flags": []})
    differ = compare(rows, second, cols) if second is not None else None
    totals = check_totals(first, rows, cols)
    for t in totals:
        if t["status"] in ("differs", "incomplete"):
            for row in rows:
                row["cells"][t["column"]]["flags"].append("total_" + t["status"])
    flagged = sum(1 for row in rows for c in row["cells"].values() if c["flags"]) + sum(
        1 for row in rows if row["flags"]
    )
    return {
        "table": table.id if table is not None else None,
        "columns": [
            {
                "key": c.key,
                "heading": c.heading,
                "field": c.field.id if c.field is not None else None,
                "kind": c.kind,
                # Before setup there are no fields, so the reading says what kind each
                # column holds and the cells are checked as that kind.
                "read_kind": c.forced if ssd is None else None,
            }
            for c in cols
        ],
        "rows": rows,
        "totals": totals,
        "notes": first.notes.strip()[:1000],
        "second_reading": second is not None,
        "readings_differ": differ,
        "flagged": flagged,
    }


def read_page(page) -> dict[str, Any]:
    """Read a stored page (twice, unless LEDGER_SECOND_READING is off) and check it."""
    from apps.ingestion.uploads import upload_storage
    from apps.query.engine import workspace_today
    from apps.storage.errors import StorageError
    from apps.storage.schema import active_schema

    with upload_storage().open(page.storage_key, "rb") as handle:
        photo = handle.read()
    try:
        ssd = active_schema(page.workspace).ssd
    except StorageError:
        ssd = None  # a page added during setup, before there are tables
    year = workspace_today(page.workspace).year
    table_id = page.table_id or None
    first = ask_reading(photo, ssd, workspace=page.workspace, table_id=table_id, year=year)
    chosen = table_id or (first.table if ssd is not None and ssd.table_by_id(first.table) else None)
    second = None
    if settings.LEDGER_SECOND_READING and first.rows:
        second = ask_reading(
            photo,
            ssd,
            workspace=page.workspace,
            table_id=chosen,
            year=year,
            columns=[c.heading for c in first.columns],
            purpose="ledger_check",
        )
    return build(first, second, ssd, chosen)
