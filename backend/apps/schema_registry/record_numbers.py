"""Record numbers the server gives, such as TLR-001 (ADR-30).

Proposed only for a table with no unique attribute of its own: a table that already has
one (a code, a tag, an email) is identified by it and gets no extra number."""

import re
from typing import Any

from .ssd import make_machine_key, new_id

VOWELS = set("AEIOU")


def singular(label: str) -> str:
    return re.sub(r"s$", "", re.sub(r"ies$", "y", label.strip()))


def prefix_for(label: str, taken: set[str]) -> str:
    """'Tailors' -> 'TLR', 'Sales' -> 'SAL', 'Orders' -> 'ORD'; unique among ``taken``."""
    letters = re.sub(r"[^A-Z]", "", singular(label).upper()) or "REC"
    short = letters[0] + "".join(c for c in letters[1:] if c not in VOWELS)
    prefix = short[:3] if len(short) >= 3 else letters[:3]
    candidate, n = prefix, 2
    while candidate in taken:
        candidate, n = f"{prefix}{n}", n + 1
    return candidate


def taken_prefixes(doc: dict[str, Any]) -> set[str]:
    return {
        f["generated"]["prefix"]
        for t in doc.get("tables", [])
        for f in t["fields"]
        if f.get("generated")
    }


def needs_record_number(table: dict[str, Any]) -> bool:
    return not any(f.get("unique") for f in table["fields"])


def add_record_number(doc: dict[str, Any], table: dict[str, Any]) -> dict[str, Any]:
    """Add a generated, unique record number field to ``table`` (first in the list)."""
    one = singular(table["label"])
    labels = {f["label"].casefold() for f in table["fields"]}
    label = f"{one} ID"
    if label.casefold() in labels:
        label = "Record number"
    prefix = prefix_for(table["label"], taken_prefixes(doc))
    field: dict[str, Any] = {
        "id": new_id("field"),
        "key": make_machine_key(label, {f["key"] for f in table["fields"]}),
        "label": label,
        "description": f"Given by Syntropy to each {one.lower()} ({prefix}-001, {prefix}-002, "
        "...) so every record can be told apart.",
        "type": "text",
        "required": False,
        "unique": True,
        "generated": {"prefix": prefix, "width": 3},
        "provenance": {"origin": "ai", "note": "Record number given by Syntropy"},
    }
    table["fields"].insert(0, field)
    return field
