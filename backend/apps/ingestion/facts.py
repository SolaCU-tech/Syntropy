"""The fact sheet: facts about the whole file, worked out by code (ADR-34, phase 3).

The design AI sees a few sample values per column and a few sample rows. Most of the
mistakes owners found came from what samples hide: a dropdown value that first appears on
row 300, a name that repeats on row 80, a company total copied onto each of its branches.
Code can see every row for free, so before any AI call it works out:

* for each column: whether its values are unique, which values repeat (and how often),
  every value when there are few kinds (up to ``ALL_VALUES``), and the range of numbers;
* for each column whose values repeat (a name, a code): the other columns that hold one
  value per name ("Lifetime spend is the same on every row of each client name"), which
  says those rows are one thing split up, not separate records with their own numbers;
* for each pair of columns in different sheets: how many of one column's values appear in
  the other ("48 of 50 Waybills client names are in Clients"), with the ones that don't.

These are facts, never decisions (ADR-04): the AI decides what they mean, and the design
is still checked by code and the owner. The sheet is capped at ``MAX_CHARS`` so the prompt
stays small; the least useful parts go first.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any

from . import cells
from .profiling import SheetData

ALL_VALUES = 50  # list every value of a column with at most this many kinds
REPEATS_SHOWN = 5
MISSING_SHOWN = 5
MAX_GROUP_ROWS = 20_000  # "same within" is skipped above this many rows (cost)
MIN_MATCH_SHARE = 0.5
MAX_MATCHES = 30
MAX_SAME_WITHIN = 4  # per sheet
MAX_CHARS = 32_000  # about 8,000 tokens
MAX_TEXT = 60


def _key(value: str) -> str:
    return cells.normalize_key(value)


def _short(value: str) -> str:
    text = cells.clean_text(value)
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def _number(value: str) -> Decimal | None:
    parsed = cells.parse_number(value, money=True)
    if parsed.certainty == cells.Certainty.CERTAIN and parsed.value is not None:
        return Decimal(str(parsed.value))
    return None


def _texty(values: list[str]) -> bool:
    """Mostly words or codes (names, references), not numbers or dates."""
    if not values:
        return False
    numeric = sum(1 for v in values if _number(v) is not None or cells.looks_like_date(v))
    return numeric / len(values) < 0.5


def column_facts(header: str, values: list[str]) -> dict[str, Any]:
    """What samples can't show about one column. Its filled and distinct counts are in the
    column profile already, so they aren't repeated here."""
    filled = [v for v in values if not cells.is_blank(v)]
    counts = Counter(_key(v) for v in filled)
    shown: dict[str, str] = {}
    for v in filled:
        shown.setdefault(_key(v), _short(v))
    facts: dict[str, Any] = {"header": header}
    if not filled:
        return facts
    facts["unique"] = len(counts) == len(filled)
    repeats = [(k, n) for k, n in counts.most_common(REPEATS_SHOWN) if n > 1]
    if sum(1 for v in filled if cells.looks_like_date(v)) >= len(filled) * 0.8:
        return facts  # dates: their order and range are in the column profile already
    numbers = [n for n in (_number(v) for v in filled) if n is not None]
    if numbers and len(numbers) >= len(filled) * 0.8:
        facts["numbers"] = {"min": str(min(numbers)), "max": str(max(numbers))}
    elif len(counts) <= ALL_VALUES and len(counts) < len(filled):
        facts["all_values"] = [shown[k] for k, _n in sorted(counts.items(), key=lambda kv: -kv[1])]
    elif repeats:
        facts["repeats"] = [[shown[k], n] for k, n in repeats]
    return facts


def same_within(sheet: SheetData) -> list[dict[str, Any]]:
    """Columns that hold one value per repeated name: for a column whose values repeat (a
    client name), the other columns that are the same on every row of each name and differ
    between names (a company-level total copied onto each branch row)."""
    if len(sheet.rows) > MAX_GROUP_ROWS:
        return []
    columns = [sheet.column(i) for i in range(len(sheet.headers))]
    found = []
    for g, header in enumerate(sheet.headers):
        values = columns[g]
        filled = [v for v in values if not cells.is_blank(v)]
        kinds = {_key(v) for v in filled}
        if len(kinds) < 3 or len(kinds) == len(filled) or not _texty(filled):
            continue
        groups: dict[str, list[int]] = defaultdict(list)
        for i, v in enumerate(values):
            if not cells.is_blank(v):
                groups[_key(v)].append(i)
        multi = [rows for rows in groups.values() if len(rows) > 1]
        if len(multi) < 2:
            continue
        constant = []
        for c, other in enumerate(sheet.headers):
            if c == g:
                continue
            col = columns[c]
            per_group = []
            for rows in multi:
                seen = {_key(col[i]) for i in rows}
                if len(seen) != 1:
                    break
                per_group.append(seen.pop())
            else:
                if len(set(per_group)) > 1 and any(per_group):
                    constant.append(other)
        if constant and len(found) < MAX_SAME_WITHIN:
            found.append(
                {
                    "name_column": header,
                    "names": len(kinds),
                    "rows": len(filled),
                    "names_on_several_rows": len(multi),
                    "same_on_every_row_of_a_name": constant,
                }
            )
    return found


def matches(sheets: list[tuple[str, SheetData]]) -> list[dict[str, Any]]:
    """For columns in different sheets: how many of one's values the other holds."""
    candidates = []
    for file, sheet in sheets:
        for i, header in enumerate(sheet.headers):
            filled = [v for v in sheet.column(i) if not cells.is_blank(v)]
            kinds = {_key(v): _short(v) for v in filled}
            if len(kinds) >= 3 and _texty(filled):
                candidates.append((f"{sheet.name}.{header}", file, sheet.name, kinds))
    found = []
    for a_name, a_file, a_sheet, a_values in candidates:
        for b_name, b_file, b_sheet, b_values in candidates:
            if (a_file, a_sheet) == (b_file, b_sheet):
                continue
            inside = [k for k in a_values if k in b_values]
            share = len(inside) / len(a_values)
            if share < MIN_MATCH_SHARE:
                continue
            missing = [a_values[k] for k in a_values if k not in b_values]
            entry: dict[str, Any] = {
                "values_of": a_name,
                "found_in": b_name,
                "found": len(inside),
                "of": len(a_values),
            }
            if missing:
                entry["not_found"] = missing[:MISSING_SHOWN]
            found.append((share, len(inside), entry))
    found.sort(key=lambda t: (-t[0], -t[1], t[2]["values_of"], t[2]["found_in"]))
    return [entry for _share, _n, entry in found[:MAX_MATCHES]]


def fact_sheet(sheets: list[tuple[str, SheetData]]) -> dict[str, Any]:
    """Facts about every row of every sheet; ``sheets`` are (file name, sheet) pairs."""
    sheets = [(f, s) for f, s in sheets if s.headers and s.rows]
    facts: dict[str, Any] = {
        "about": "Worked out by code from every row of every file, not from samples.",
        "sheets": [
            {
                "file": file,
                "sheet": sheet.name,
                "rows": len(sheet.rows),
                "columns": [column_facts(h, sheet.column(i)) for i, h in enumerate(sheet.headers)],
                **({"same_within": sw} if (sw := same_within(sheet)) else {}),
            }
            for file, sheet in sheets
        ],
        "matches": matches(sheets),
    }
    return _fit(facts)


def _fit(facts: dict[str, Any]) -> dict[str, Any]:
    """Keep the sheet under MAX_CHARS, dropping the least useful parts first: long value
    lists, then repeats and number ranges, then the weakest matches. Never whole columns'
    uniqueness or the same-within findings, which samples can't show at all."""

    def size() -> int:
        return len(json.dumps(facts, ensure_ascii=False))

    def columns():
        return [c for s in facts["sheets"] for c in s["columns"]]

    steps = [
        lambda: _cut_values(columns(), 20),
        lambda: _cut_values(columns(), 10),
        lambda: [c.pop("repeats", None) for c in columns()],
        lambda: [c.pop("numbers", None) for c in columns()],
        lambda: facts.__setitem__("matches", facts["matches"][:10]),
        lambda: _cut_values(columns(), 5),
    ]
    for step in steps:
        if size() <= MAX_CHARS:
            break
        step()
    for s in facts["sheets"]:
        # Columns with nothing left to say beyond being unique or not.
        s["columns"] = [c for c in s["columns"] if len(c) > 1]
    return facts


def _cut_values(columns: list[dict[str, Any]], limit: int) -> None:
    for c in columns:
        if len(c.get("all_values", [])) > limit:
            c["all_values"] = c["all_values"][:limit]
            c["all_values_cut"] = True
