"""Write a golden case: case.json, the recorded design and the expected answers.

The expected record values are the spreadsheet's own: every cell of every table, as
LibreOffice works it out. Curated checks (totals, review questions, Ask answers) are added by
each case's builder from the same values with plain Python.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .kit import csv_rows, plain, sheet_rows, write_json


def _key_field(table: dict[str, Any]) -> dict[str, Any]:
    fields = table["fields"]
    for test in (
        lambda f: f.get("unique") and f.get("role") == "title",
        lambda f: f.get("unique") and f["kind"] == "text",
        lambda f: f.get("role") == "title",
    ):
        found = [f for f in fields if test(f)]
        if found:
            return found[0]
    return fields[0]


def table_values(table: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """{"key": field label, "records": {key value: {field label: value}}} for one table."""
    key = _key_field(table)
    keys = [str(plain(r.get(key["source_column"]))).strip() for r in rows]
    by_row = (
        table.get("one_record_per") != "distinct_title"
        and len(set(keys)) < len(keys)
        and all("#row" in r for r in rows)
    )
    records: dict[str, dict[str, Any]] = {}
    for row in rows:
        k = row["#row"] if by_row else row.get(key["source_column"])
        if k in (None, ""):
            continue
        k = str(plain(k)).strip()
        values = {}
        for f in table["fields"]:
            # A number counted in a column's words has an answer of its own, by its label.
            col = f["label"] if f.get("count_word") else f.get("source_column") or f["label"]
            if col not in row:
                continue
            values[f["label"]] = plain(row.get(col))
        if table.get("one_record_per") == "distinct_title" and k in records:
            continue
        records[k] = values
    # Codes and numbers that name something (receipt 4101, phone 0803..., INV-70001) stay
    # text: never summed, never stripped of a leading 0 or read as a negative number.
    codes = [
        f["label"]
        for f in table["fields"]
        if f["kind"] == "text"
        and any(
            isinstance(r.get(f.get("source_column")), int | float)
            or str(r.get(f.get("source_column")) or "").lstrip("+-").replace(" ", "")[:1].isdigit()
            or "-" in str(r.get(f.get("source_column")) or "")[1:]
            for r in rows
        )
    ]
    # "#row": records are found by the file row they came from (no field is unique).
    return {"key": "#row" if by_row else key["label"], "records": records, "text": codes}


def write_case(
    case_dir: Path,
    *,
    business: dict[str, Any],
    files: list[str],
    today: str,
    design: dict[str, Any],
    values_file: Path | None = None,
    rows: dict[str, list[dict[str, Any]]] | None = None,
    checks: dict[str, Any] | None = None,
    title: str = "",
    notes: str = "",
) -> dict[str, Any]:
    tables = {}
    for table in design["tables"]:
        name = table["source_file"]
        own = (rows or {}).get(table["label"]) or (rows or {}).get(table["source_sheet"])
        if own is not None:
            # The case's own rows: what the owner meant, worked out in Python.
            tables[table["label"]] = table_values(table, own)
            continue
        if name.lower().endswith(".csv"):
            found = csv_rows(case_dir / "files" / name)
        else:
            found = sheet_rows(values_file or case_dir / "files" / name, table["source_sheet"])
        tables[table["label"]] = table_values(table, found)
    write_json(
        case_dir / "case.json",
        {"title": title, "notes": notes, "business": business, "files": files, "today": today},
    )
    write_json(case_dir / "proposal.json", design)
    checks = dict(checks or {})
    for label, names in checks.pop("renamed", {}).items():
        tables[label]["renamed"] = names
    expected = {"tables": tables, **checks}
    write_json(case_dir / "expected.json", expected)
    return expected
