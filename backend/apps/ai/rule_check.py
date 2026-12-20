"""Check a rule written in column names against the rows of the owner's file (ADR-32).

The AI proposes how a value is worked out (``=[Qty]*[Unit price]``) when the file has no
formula for it. Before Syntropy trusts that, it works the rule out on every row that has a
value in that column and compares: all rows agree, the rule is kept ("checked against your
rows"); some disagree, the owner decides. Nothing here knows any business words.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from apps.schema_registry.ssd import rules as rule_lang


def _norm(text: str | None) -> str:
    return re.sub(r"[\s._-]+", " ", (text or "").casefold()).strip()


# Only a currency code or symbol may stand before or after the number: "INV-70001" or
# "SKU100" are codes, not numbers, and must stay text (they are lookup keys).
_CODES = "NGN|GHS|KES|ZAR|XOF|XAF|EGP|UGX|TZS|RWF|USD|GBP|EUR|CAD|AUD|INR|JPY|CNY"
_NUMBER = re.compile(
    rf"^\(?\s*(?:(?:{_CODES})(?!-)|[^\w\s.\-(])?\s*(-?\d+(?:\.\d+)?)\s*(?:{_CODES})?\s*(%)?\)?$",
    re.IGNORECASE,
)


def cell_value(text: Any) -> Decimal | str | None:
    """A file cell as a number when it reads as one (₦1,200.50, 12%, (30)), else text."""
    if text is None:
        return None
    raw = str(text).strip()
    if not raw:
        return None
    m = _NUMBER.match(raw.replace(",", ""))
    if m is None:
        return raw
    try:
        value = Decimal(m.group(1))
    except InvalidOperation:
        return raw
    if raw.startswith("(") and raw.endswith(")"):
        value = -value
    if m.group(2):
        value /= 100
    return value


@dataclass
class CheckResult:
    checked: int = 0
    mismatches: list[int] = field(default_factory=list)  # file row numbers
    checked_rows: list[int] = field(default_factory=list)  # file row numbers

    @property
    def agrees(self) -> bool:
        return self.checked > 0 and not self.mismatches


@dataclass(frozen=True)
class RuleException:
    """Rows a rule doesn't fit, all told apart by one value of another column (a status
    "Cancelled", a type "Sample"), with the same value in the rule's column (0)."""

    column: str  # the file column that tells them apart
    value: str  # its value, as written in the file
    result: Decimal | str  # what the rule's column holds on those rows
    rows: int


# A column that sorts rows into a few kinds (a status, a type, a flag), not a name or a code.
MAX_KINDS = 20
MIN_EXCEPTIONS = 2


class _Sheet:
    def __init__(self, source: Any):
        self.source = source
        self.columns = {_norm(h): i for i, h in enumerate(source.headers)}
        self._index: dict[int, dict[str, list[list[str]]]] = {}

    def col(self, header: str) -> int:
        i = self.columns.get(_norm(header))
        if i is None:
            raise KeyError(header)
        return i

    def value(self, row: list[str], header: str) -> Decimal | str | None:
        i = self.col(header)
        return cell_value(row[i] if i < len(row) else "")

    def rows_where(self, header: str, value: Any) -> list[list[str]]:
        i = self.col(header)
        if i not in self._index:
            index: dict[str, list[list[str]]] = {}
            for row in self.source.rows:
                index.setdefault(_key(cell_value(row[i] if i < len(row) else "")), []).append(row)
            self._index[i] = index
        return self._index[i].get(_key(value), [])


def _key(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return _norm(str(value))


class RowChecker:
    def __init__(self, sources: list[Any]):
        self.sheets = {_norm(s.sheet): _Sheet(s) for s in sources}

    def sheet(self, name: str) -> _Sheet:
        found = self.sheets.get(_norm(name))
        if found is None:
            raise KeyError(name)
        return found

    def check(self, rule: dict[str, Any], sheet: str, column: str) -> CheckResult:
        """Work ``rule`` out on each row of ``sheet`` that has a value in ``column``."""
        result = CheckResult()
        try:
            own = self.sheet(sheet)
            own.col(column)
        except KeyError:
            return result
        numbers = own.source.row_numbers or []
        sums = _arithmetic_columns(rule.get("expr")) if rule["kind"] != "total" else set()
        for n, row in enumerate(own.source.rows):
            actual = own.value(row, column)
            if actual is None:
                continue
            if any(isinstance(own.value(row, c), str) for c in sums if c in own.columns):
                # An input on this row isn't a readable number ("1k", "about 500"): the
                # review asks about that value; it says nothing about the rule.
                continue
            try:
                expected = self.work_out(rule, own, row)
            except (KeyError, ArithmeticError):
                return CheckResult()  # the rule reads something the file doesn't have
            result.checked += 1
            result.checked_rows.append(numbers[n] if n < len(numbers) else n + 2)
            if not same(expected, actual):
                result.mismatches.append(numbers[n] if n < len(numbers) else n + 2)
        return result

    def exceptions(
        self, rule: dict[str, Any], sheet: str, column: str, result: CheckResult
    ) -> list[RuleException]:
        """Every way to explain the rows ``rule`` doesn't fit by a single value of another
        column: each such row has that value and the same value in ``column``, and no row
        the rule fits has it. Only for a column of a few kinds that repeat, and at least
        MIN_EXCEPTIONS rows, so a name or a one-off can't pass for a reason."""
        if not result.mismatches or len(result.mismatches) < MIN_EXCEPTIONS:
            return []
        try:
            own = self.sheet(sheet)
            own.col(column)
        except KeyError:
            return []
        numbers = own.source.row_numbers or [i + 2 for i in range(len(own.source.rows))]
        by_number = dict(zip(numbers, own.source.rows, strict=False))
        odd = [by_number[n] for n in result.mismatches if n in by_number]
        missed = set(result.mismatches)
        fits = [by_number[n] for n in result.checked_rows if n in by_number and n not in missed]
        if len(odd) != len(result.mismatches) or not fits:
            return []
        held = {_key(own.value(r, column)) for r in odd}
        if len(held) != 1:
            return []  # those rows hold different values: nothing simple to say about them
        result_value = own.value(odd[0], column)
        reads = _all_columns(rule) | {_norm(column)}
        found = []
        for header in own.source.headers:
            if _norm(header) in reads:
                continue
            i = own.col(header)
            keys = {
                _key(cell_value(r[i] if i < len(r) else ""))
                for r in own.source.rows
                if cell_value(r[i] if i < len(r) else "") is not None
            }
            if not 1 < len(keys) <= MAX_KINDS or len(keys) * 2 > len(own.source.rows):
                continue
            values = {_key(own.value(r, header)) for r in odd}
            if len(values) != 1 or "" in values:
                continue
            value = values.pop()
            if any(_key(own.value(r, header)) == value for r in fits):
                continue
            raw = str(odd[0][i]).strip()
            found.append(RuleException(header, raw, result_value, len(odd)))  # type: ignore[arg-type]
        return found

    def work_out(self, rule: dict[str, Any], sheet: _Sheet, row: list[str]) -> Any:
        if rule["kind"] == "total":
            return self._total(rule, sheet, row)
        return rule_lang.evaluate(_as_fields(rule["expr"]), self._lookup(sheet, row))

    def _lookup(self, sheet: _Sheet, row: list[str]):
        def lookup(ref: rule_lang.Ref) -> Any:
            if ref.via is None:
                return sheet.value(row, ref.field)
            look = _LOOKUPS[ref.via]
            other = self.sheet(look["sheet"])
            matches = other.rows_where(look["key"], sheet.value(row, look["match"]))
            return other.value(matches[0], ref.field) if matches else None

        return lookup

    def _total(self, rule: dict[str, Any], sheet: _Sheet, row: list[str]) -> Decimal | None:
        source = self.sheet(rule["sheet"])
        rows = source.rows_where(rule["key"], sheet.value(row, rule["match"]))
        if rule.get("where"):
            where = _as_fields(rule["where"])
            rows = [r for r in rows if rule_lang.test(where, self._lookup(source, r))]
        if rule["agg"] == "count":
            return Decimal(len(rows))
        if rule["agg"] == "latest":
            # The file's last matching row (rows are usually kept in the order they happened).
            if not rows:
                return None
            return rule_lang.evaluate(_as_fields(rule["of"]), self._lookup(source, rows[-1]))
        values = []
        for r in rows:
            v = rule_lang.evaluate(_as_fields(rule["of"]), self._lookup(source, r))
            if isinstance(v, Decimal):
                values.append(v)
        if not values:
            return Decimal(0) if rule["agg"] == "sum" else None
        return {
            "sum": sum(values, Decimal(0)),
            "avg": sum(values, Decimal(0)) / len(values),
            "min": min(values),
            "max": max(values),
        }[rule["agg"]]


def _all_columns(node: Any) -> set[str]:
    """Every column of this row the rule reads."""
    out: set[str] = set()
    if isinstance(node, list):
        for n in node:
            out |= _all_columns(n)
    elif isinstance(node, dict):
        if "col" in node and "lookup" not in node:
            out.add(_norm(node["col"]))
        if isinstance(node.get("lookup"), dict) and node["lookup"].get("match"):
            out.add(_norm(node["lookup"]["match"]))
        for v in node.values():
            out |= _all_columns(v)
    return out


def _arithmetic_columns(node: Any, inside: bool = False) -> set[str]:
    """This row's columns that the rule adds, subtracts, multiplies or divides."""
    out: set[str] = set()
    if isinstance(node, list):
        for n in node:
            out |= _arithmetic_columns(n, inside)
    elif isinstance(node, dict):
        if "col" in node and "lookup" not in node and inside:
            out.add(_norm(node["col"]))
        for k, v in node.items():
            out |= _arithmetic_columns(v, inside or (k == "args" and "op" in node))
    return out


# Column-name nodes become rule-language refs: the field is the column, and a lookup into
# another sheet is the "via" (kept in a table so the evaluator can stay as it is).
_LOOKUPS: dict[str, dict[str, Any]] = {}


def _as_fields(node: Any) -> Any:
    if isinstance(node, list):
        return [_as_fields(n) for n in node]
    if not isinstance(node, dict):
        return node
    if "col" in node:
        out: dict[str, Any] = {"field": node["col"]}
        if "lookup" in node:
            look = node["lookup"]
            key = f"{look['sheet']}|{look['key']}|{look['match']}"
            _LOOKUPS[key] = look
            out["via"] = key
        return out
    return {k: _as_fields(v) for k, v in node.items()}


def same(expected: Any, actual: Any) -> bool:
    if isinstance(actual, Decimal):
        if expected is None:
            return actual == 0
        if not isinstance(expected, Decimal):
            return False
        return abs(expected - actual) <= max(Decimal("0.01"), abs(actual) * Decimal("0.005"))
    if expected is None:
        return False
    return _norm(str(expected)) == _norm(str(actual))
