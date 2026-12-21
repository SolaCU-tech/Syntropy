"""Scoring ledger reading against pages whose answers are known (Phase 7 exit gate).

A folder holds photos of ledger pages (page1.jpg ...) and, for each, a CSV with the same
name (page1.csv) giving what is really written: a header row of `Heading:kind` (kind is
number, date or text) and one row per ledger row, numbers plain (45000), dates as
YYYY-MM-DD. Columns are in the page's order.

Each expected cell is scored against the checked reading:

* right: the value read is the value written;
* caught: wrong, but flagged for checking (the cell or its row is flagged, or the page's
  written total for that column doesn't add up);
* missed: wrong and not flagged. The gate allows none;
* a false flag: right, but flagged anyway (costs the owner a look, not a wrong number).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .reading import align

PHOTOS = (".jpg", ".jpeg", ".png", ".webp")


@dataclass
class Expected:
    headings: list[str]
    kinds: list[str]
    rows: list[list[str]]


def load_expected(path: Path) -> Expected:
    reader = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    header, rows = reader[0], [r for r in reader[1:] if any(c.strip() for c in r)]
    headings, kinds = [], []
    for h in header:
        name, _, kind = h.partition(":")
        headings.append(name.strip())
        kinds.append((kind.strip() or "text").lower())
    return Expected(headings, kinds, [[c.strip() for c in r] for r in rows])


def same(kind: str, expected: str, got: str | None) -> bool:
    if got is None:
        return expected == ""
    if kind == "number":
        try:
            return Decimal(expected.replace(",", "")) == Decimal(got)
        except InvalidOperation:
            return False
    return " ".join(expected.lower().split()) == " ".join(str(got).lower().split())


@dataclass
class Score:
    cells: int = 0
    right: int = 0
    caught: int = 0
    missed: int = 0
    false_flags: int = 0
    details: list[dict[str, Any]] = field(default_factory=list)

    def add(self, other: Score) -> None:
        for name in ("cells", "right", "caught", "missed", "false_flags"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.details += other.details

    @property
    def accuracy(self) -> float:
        return self.right / self.cells if self.cells else 0.0


def score_page(name: str, expected: Expected, reading: dict[str, Any]) -> Score:
    s = Score()
    cols = reading["columns"]
    bad_columns = {
        t["column"] for t in reading["totals"] if t["status"] in ("differs", "incomplete")
    }
    got_rows = reading["rows"]
    key = lambda vals: tuple(" ".join(str(v or "").lower().split()) for v in vals)  # noqa: E731
    a = [key(r) for r in expected.rows]
    b = [key(row["cells"][c["key"]]["value"] for c in cols) for row in got_rows]
    pairs = align(a, b)
    for i, row in enumerate(expected.rows):
        j = pairs.get(i)
        for n, want in enumerate(row):
            kind = expected.kinds[n] if n < len(expected.kinds) else "text"
            s.cells += 1
            col = cols[n]["key"] if n < len(cols) else None
            if j is None or col is None:
                caught = bool(bad_columns)  # a missing row shows up in a total
                s.caught += caught
                s.missed += not caught
                s.details.append(
                    {
                        "page": name,
                        "row": i + 1,
                        "column": n + 1,
                        "want": want,
                        "got": None,
                        "caught": caught,
                    }
                )
                continue
            cell = got_rows[j]["cells"][col]
            flagged = bool(cell["flags"] or got_rows[j]["flags"] or col in bad_columns)
            if same(kind, want, cell["value"]):
                s.right += 1
                s.false_flags += bool(cell["flags"])
            else:
                s.caught += flagged
                s.missed += not flagged
                s.details.append(
                    {
                        "page": name,
                        "row": i + 1,
                        "column": n + 1,
                        "want": want,
                        "got": cell["value"],
                        "text": cell["text"],
                        "caught": flagged,
                    }
                )
    return s


def pages(folder: Path) -> list[tuple[Path, Path]]:
    out = []
    for photo in sorted(folder.iterdir()):
        if photo.suffix.lower() in PHOTOS:
            answer = photo.with_suffix(".csv")
            if answer.exists():
                out.append((photo, answer))
    return out
