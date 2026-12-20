"""Read-only checks the AI can run on the owner's whole file (ADR-34, phases 4 and 5).

The design AI, and separately the independent QA AI, may ask for up to ``MAX_CHECKS`` checks
a round from the fixed menu below. Trusted code runs each one on every row and returns a
short answer (at most ``EXAMPLES`` example rows), which the AI then cites as evidence.

The checks only read the uploaded file: nothing here can change a design, a record or a
setting (ADR-06). An unknown sheet or column is answered with an error, never guessed.

Checks:

* ``values``: every value of a column, with counts;
* ``unique``: is a column unique, and which values repeat (with their rows);
* ``same_within``: does a column hold one value for each repeated name;
* ``match``: how many values of one column appear in a column of another sheet;
* ``compare_total``: does a column equal the sum (or count) of matching rows of another
  sheet, optionally only those where a column has (or hasn't) a value;
* ``rows_where``: the rows where a column compares with a value;
* ``rows_share``: what a set of rows has in common that no other row has;
* ``try_rule``: which rows a formula in column names (``=[Qty]*[Price]``) disagrees with.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from .rule_check import RowChecker, _norm, cell_value, same

MAX_CHECKS = 15
EXAMPLES = 10
MAX_VALUES = 50
MAX_ANSWER_CHARS = 2_500
MAX_TEXT = 80

CheckName = Literal[
    "values",
    "unique",
    "same_within",
    "match",
    "compare_total",
    "rows_where",
    "rows_share",
    "try_rule",
]
Op = Literal["eq", "ne", "gt", "gte", "lt", "lte", "empty", "not_empty", "contains"]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]


class CheckRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)]
    check: CheckName
    sheet: Short
    column: Short | None = None
    name_column: Short | None = None
    other_sheet: Short | None = None
    other_column: Short | None = None
    key_column: Short | None = None
    other_key_column: Short | None = None
    agg: Literal["sum", "count"] | None = None
    where_column: Short | None = None
    op: Op | None = None
    value: Short | None = None
    rows: Annotated[list[int], Field(max_length=200)] | None = None
    formula: Annotated[str, StringConstraints(strip_whitespace=True, max_length=600)] | None = None
    why: Short | None = None

    @model_validator(mode="before")
    @classmethod
    def _from_params(cls, data: Any) -> Any:
        """The AI names a check's arguments as "name=value" strings (``params``), which keeps
        the answer schema small enough for every provider (Gemini refuses a schema with many
        optional fields). Named fields are read too, as older recordings have them."""
        if not isinstance(data, dict) or not data.get("params"):
            return data
        out = {k: v for k, v in data.items() if k != "params"}
        for item in data["params"]:
            name, sep, value = str(item).partition("=")
            name, value = name.strip().lower(), value.strip()
            if not sep or name not in PARAMS or not value:
                continue
            if name == "rows":
                out["rows"] = [int(n) for n in re.findall(r"\d+", value)][:200]
            else:
                out[name] = value
        return out

    @field_validator("op", "agg", mode="before")
    @classmethod
    def _lower(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value


PARAMS = (
    "column",
    "name_column",
    "other_sheet",
    "other_column",
    "key_column",
    "other_key_column",
    "agg",
    "where_column",
    "op",
    "value",
    "rows",
    "formula",
)


class CheckPlan(BaseModel):
    """One round of the AI's investigation: the checks it wants, or done."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    checks: list[CheckRequest] = []
    done: bool = False

    @field_validator("checks", mode="before")
    @classmethod
    def _at_most(cls, value: Any) -> Any:
        return value[:MAX_CHECKS] if isinstance(value, list) else value


# Kept small on purpose: every field required, no optional or nullable fields, no length
# limits. Gemini refuses a schema whose optional fields multiply its states ("too many states
# for serving"); the arguments travel as "name=value" strings instead (see MENU).
CHECK_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "checks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "check": {"type": "string", "enum": list(CheckName.__args__)},
                    "sheet": {"type": "string"},
                    "params": {"type": "array", "items": {"type": "string"}},
                    "why": {"type": "string"},
                },
                "required": ["id", "check", "sheet", "params", "why"],
            },
        },
        "done": {"type": "boolean"},
    },
    "required": ["checks", "done"],
}

MENU = """\
Checks you can ask for (each reads every row; answers are short):
- values {sheet, column}: every value of the column, with counts.
- unique {sheet, column}: is it unique; which values repeat, on which rows.
- same_within {sheet, name_column, column}: does column hold one value for each repeated \
name in name_column (a company total copied onto each branch row)?
- match {sheet, column, other_sheet, other_column}: how many values of column appear in \
other_column, and which don't.
- compare_total {sheet, key_column, column, other_sheet, other_key_column, other_column, \
agg: sum|count, optional where_column + op + value on the other sheet}: does column equal \
the sum (or count) of the other sheet's rows whose other_key_column matches key_column?
- rows_where {sheet, where_column, op: eq|ne|gt|gte|lt|lte|empty|not_empty|contains, value}: \
the rows that match, with their values.
- rows_share {sheet, rows: [file row numbers]}: what those rows have in common that no \
other row has.
- try_rule {sheet, column, formula}: which rows disagree with a formula written with column \
names in square brackets, e.g. =[Qty]*[Price] or =SUMIFS(Sales![Amount],Sales![Client],[Name]).
Give each check an id (c1, c2, ...) and its arguments in params as "name=value" strings, \
e.g. {"id": "c1", "check": "match", "sheet": "Sales", "params": ["column=Customer", \
"other_sheet=Customers", "other_column=Name"], "why": "..."}; rows as "rows=12,14,40". At \
most 15 checks. Name sheets and columns exactly as in the file."""


class _Error(Exception):
    pass


def _short(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    text = " ".join(str(value).split())
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


class Investigator:
    """Runs checks on the owner's sheets (``SourceSheet`` objects, as the builder uses)."""

    def __init__(self, sources: list[Any]):
        self.sources = sources
        self.checker = RowChecker(sources)
        self.letters = {s.sheet: s.letters for s in sources}

    def run(self, requests: list[CheckRequest]) -> list[dict[str, Any]]:
        answers = []
        for request in requests[:MAX_CHECKS]:
            try:
                answer = getattr(self, f"_{request.check}")(request)
            except _Error as exc:
                answer = {"error": str(exc)}
            except (KeyError, ValueError, ArithmeticError) as exc:
                answer = {"error": f"couldn't run this check ({type(exc).__name__}: {exc})"[:200]}
            answers.append({"id": request.id, "check": request.check, "answer": _cap(answer)})
        return answers

    # Helpers

    def _sheet(self, name: str | None):
        if not name:
            raise _Error("name a sheet")
        try:
            return self.checker.sheet(name)
        except KeyError:
            names = [s.sheet for s in self.sources]
            raise _Error(f"no sheet {name!r}; sheets are {names}") from None

    def _col(self, sheet, header: str | None) -> int:
        if not header:
            raise _Error("name a column")
        try:
            return sheet.col(header)
        except KeyError:
            raise _Error(
                f"no column {header!r} in {sheet.source.sheet}; columns are {sheet.source.headers}"
            ) from None

    @staticmethod
    def _cell(row: list[str], i: int) -> Any:
        return cell_value(row[i] if i < len(row) else "")

    @staticmethod
    def _numbers(sheet) -> list[int]:
        return sheet.source.row_numbers or [i + 2 for i in range(len(sheet.source.rows))]

    def _row_view(self, sheet, row: list[str], number: int, focus: list[str]) -> dict[str, Any]:
        view: dict[str, Any] = {"row": number}
        headers = sheet.source.headers
        shown = [h for h in focus if h] + [h for h in headers if h not in focus]
        for h in shown[:8]:
            view[h] = _short(self._cell(row, sheet.col(h)))
        return view

    # The checks

    def _values(self, r: CheckRequest) -> dict[str, Any]:
        sheet = self._sheet(r.sheet)
        i = self._col(sheet, r.column)
        counts: Counter[str] = Counter()
        shown: dict[str, Any] = {}
        for row in sheet.source.rows:
            v = self._cell(row, i)
            if v is None:
                counts["(empty)"] += 1
                shown.setdefault("(empty)", "(empty)")
                continue
            k = _norm(str(v))
            counts[k] += 1
            shown.setdefault(k, _short(v))
        top = counts.most_common(MAX_VALUES)
        out: dict[str, Any] = {"kinds": len(counts), "values": [[shown[k], n] for k, n in top]}
        if len(counts) > MAX_VALUES:
            out["more_kinds"] = len(counts) - MAX_VALUES
        return out

    def _unique(self, r: CheckRequest) -> dict[str, Any]:
        sheet = self._sheet(r.sheet)
        i = self._col(sheet, r.column)
        rows_of: dict[str, list[int]] = defaultdict(list)
        shown: dict[str, Any] = {}
        empty = 0
        for row, n in zip(sheet.source.rows, self._numbers(sheet), strict=False):
            v = self._cell(row, i)
            if v is None:
                empty += 1
                continue
            k = _norm(str(v))
            rows_of[k].append(n)
            shown.setdefault(k, _short(v))
        repeats = {k: rows for k, rows in rows_of.items() if len(rows) > 1}
        out: dict[str, Any] = {
            "unique": not repeats,
            "values": len(rows_of),
            "filled_rows": sum(len(v) for v in rows_of.values()),
            "empty_rows": empty,
        }
        if repeats:
            out["repeated_values"] = len(repeats)
            out["examples"] = [
                {"value": shown[k], "rows": rows[:6]}
                for k, rows in sorted(repeats.items(), key=lambda kv: -len(kv[1]))[:EXAMPLES]
            ]
        return out

    def _same_within(self, r: CheckRequest) -> dict[str, Any]:
        sheet = self._sheet(r.sheet)
        g = self._col(sheet, r.name_column)
        c = self._col(sheet, r.column)
        groups: dict[str, list[tuple[int, Any]]] = defaultdict(list)
        names: dict[str, Any] = {}
        for row, n in zip(sheet.source.rows, self._numbers(sheet), strict=False):
            name = self._cell(row, g)
            if name is None:
                continue
            k = _norm(str(name))
            names.setdefault(k, _short(name))
            groups[k].append((n, self._cell(row, c)))
        multi = {k: v for k, v in groups.items() if len(v) > 1}
        differ = {k: v for k, v in multi.items() if len({_norm(str(x)) for _n, x in v}) > 1}
        out: dict[str, Any] = {
            "names": len(groups),
            "names_on_several_rows": len(multi),
            "one_value_per_name": not differ and bool(multi),
            "names_with_different_values": len(differ),
        }
        if differ:
            out["examples"] = [
                {"name": names[k], "rows": [[n, _short(x)] for n, x in v[:5]]}
                for k, v in list(differ.items())[:EXAMPLES]
            ]
        elif multi:
            out["examples"] = [
                {"name": names[k], "value": _short(v[0][1]), "rows": len(v)}
                for k, v in list(multi.items())[:5]
            ]
        return out

    def _match(self, r: CheckRequest) -> dict[str, Any]:
        a = self._sheet(r.sheet)
        b = self._sheet(r.other_sheet)
        ai = self._col(a, r.column)
        bi = self._col(b, r.other_column)
        theirs = {_norm(str(v)) for row in b.source.rows if (v := self._cell(row, bi)) is not None}
        ours: dict[str, Any] = {}
        for row in a.source.rows:
            v = self._cell(row, ai)
            if v is not None:
                ours.setdefault(_norm(str(v)), _short(v))
        missing = [shown for k, shown in ours.items() if k not in theirs]
        out: dict[str, Any] = {"values": len(ours), "found": len(ours) - len(missing)}
        if missing:
            out["not_found"] = missing[:EXAMPLES]
            out["not_found_count"] = len(missing)
        return out

    def _compare_total(self, r: CheckRequest) -> dict[str, Any]:
        own = self._sheet(r.sheet)
        other = self._sheet(r.other_sheet)
        ki = self._col(own, r.key_column)
        ci = self._col(own, r.column)
        oki = self._col(other, r.other_key_column)
        ovi = self._col(other, r.other_column) if (r.agg or "sum") == "sum" else None
        wi = self._col(other, r.where_column) if r.where_column else None
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for row in other.source.rows:
            if wi is not None and not _test(self._cell(row, wi), r.op or "eq", r.value):
                continue
            key = self._cell(row, oki)
            if key is None:
                continue
            if ovi is None:
                totals[_norm(str(key))] += 1
            else:
                v = self._cell(row, ovi)
                if isinstance(v, Decimal):
                    totals[_norm(str(key))] += v
        agree, differ = 0, []
        for row, n in zip(own.source.rows, self._numbers(own), strict=False):
            key, have = self._cell(row, ki), self._cell(row, ci)
            if key is None or have is None:
                continue
            want = totals.get(_norm(str(key)), Decimal(0))
            if same(want, have):
                agree += 1
            else:
                differ.append(
                    {"row": n, "key": _short(key), "file": _short(have), "total": _short(want)}
                )
        out: dict[str, Any] = {"rows_compared": agree + len(differ), "agree": agree}
        if differ:
            out["differ"] = len(differ)
            out["examples"] = differ[:EXAMPLES]
        return out

    def _rows_where(self, r: CheckRequest) -> dict[str, Any]:
        sheet = self._sheet(r.sheet)
        i = self._col(sheet, r.where_column or r.column)
        header = sheet.source.headers[i]
        hits = [
            (row, n)
            for row, n in zip(sheet.source.rows, self._numbers(sheet), strict=False)
            if _test(self._cell(row, i), r.op or "eq", r.value)
        ]
        return {
            "rows": len(hits),
            "of": len(sheet.source.rows),
            "examples": [self._row_view(sheet, row, n, [header]) for row, n in hits[:EXAMPLES]],
        }

    def _rows_share(self, r: CheckRequest) -> dict[str, Any]:
        sheet = self._sheet(r.sheet)
        wanted = set(r.rows or [])
        if not wanted:
            raise _Error("list the file row numbers to compare")
        numbers = self._numbers(sheet)
        inside = [row for row, n in zip(sheet.source.rows, numbers, strict=False) if n in wanted]
        outside = [
            row for row, n in zip(sheet.source.rows, numbers, strict=False) if n not in wanted
        ]
        if not inside:
            raise _Error("none of those rows are in the sheet")
        shared, also_elsewhere = [], []
        for h in sheet.source.headers:
            i = sheet.col(h)
            values = {_norm(str(self._cell(row, i))) for row in inside}
            if len(values) != 1:
                continue
            value = self._cell(inside[0], i)
            key = next(iter(values))
            others = sum(1 for row in outside if _norm(str(self._cell(row, i))) == key)
            entry = {"column": h, "value": _short(value)}
            if others:
                also_elsewhere.append({**entry, "other_rows_with_it": others})
            else:
                shared.append(entry)
        return {
            "rows": len(inside),
            "only_these_rows_have": shared,
            "these_rows_share_but_others_have_too": also_elsewhere[:EXAMPLES],
        }

    def _try_rule(self, r: CheckRequest) -> dict[str, Any]:
        from apps.ingestion.formulas import Untranslatable, translate_named

        sheet = self._sheet(r.sheet)
        self._col(sheet, r.column)
        if not r.formula:
            raise _Error("give a formula, e.g. =[Qty]*[Price]")
        try:
            rule = translate_named(r.formula, sheet.source.sheet, self.letters)
        except Untranslatable as exc:
            raise _Error(f"couldn't read the formula ({exc})") from None
        result = self.checker.check(rule, sheet.source.sheet, r.column)
        out: dict[str, Any] = {
            "rows_checked": result.checked,
            "agree": result.checked - len(result.mismatches),
        }
        if result.mismatches:
            numbers = self._numbers(sheet)
            by_number = dict(zip(numbers, sheet.source.rows, strict=False))
            out["disagree_rows"] = result.mismatches[: EXAMPLES * 3]
            out["examples"] = []
            for n in result.mismatches[:EXAMPLES]:
                row = by_number.get(n)
                if row is None:
                    continue
                try:
                    worked = self.checker.work_out(rule, sheet, row)
                except (KeyError, ArithmeticError):
                    worked = None
                out["examples"].append(
                    {
                        "row": n,
                        "file": _short(sheet.value(row, r.column)),
                        "formula_gives": _short(worked),
                    }
                )
            exceptions = self.checker.exceptions(rule, sheet.source.sheet, r.column, result)
            if exceptions:
                out["all_disagreeing_rows_have"] = [
                    {"column": e.column, "value": e.value, "and_hold": _short(e.result)}
                    for e in exceptions
                ]
        return out


def _test(value: Any, op: str, wanted: str | None) -> bool:
    if op == "empty":
        return value is None
    if op == "not_empty":
        return value is not None
    if value is None:
        return False
    target = cell_value(wanted)
    if op == "contains":
        return _norm(str(wanted or "")) in _norm(str(value))
    if op in ("eq", "ne"):
        equal = (
            same(target, value)
            if isinstance(target, Decimal)
            else _norm(str(value)) == _norm(str(wanted or ""))
        )
        return equal if op == "eq" else not equal
    if not isinstance(value, Decimal) or not isinstance(target, Decimal):
        return False
    return {
        "gt": value > target,
        "gte": value >= target,
        "lt": value < target,
        "lte": value <= target,
    }[op]


def _cap(answer: dict[str, Any]) -> dict[str, Any]:
    """Keep each answer short: drop examples until it fits."""
    while len(json.dumps(answer, ensure_ascii=False, default=str)) > MAX_ANSWER_CHARS:
        for key in (
            "examples",
            "values",
            "not_found",
            "disagree_rows",
            "these_rows_share_but_others_have_too",
        ):
            items = answer.get(key)
            if isinstance(items, list) and len(items) > 1:
                answer[key] = items[: max(1, len(items) // 2)]
                answer["cut"] = True
                break
        else:
            break
    return answer
