"""Worked-out field rules (ADR-32, spec section 8): the expression language.

A rule is plain JSON, never code and never a spreadsheet formula. It only knows general
building blocks (fields, links, numbers, arithmetic, conditions and totals), never anything
about a particular kind of business, so the same engine serves a sale's line total, a
clinic's bill or a school's fees owed.

Expressions (``Expr``)::

    {"number": "12.5"}                     a constant number (a decimal string)
    {"text": "bulk"}                       a constant text (an enum option key for enums)
    {"field": "fld_qty"}                   a field of this record
    {"field": "fld_price", "via": "fld_product"}
                                           a field of the record this one links to through
                                           its reference field ``via``
    {"op": "+", "args": [Expr, Expr, ...]} also "-", "*", "/", "min", "max"
    {"op": "round", "args": [Expr], "places": 2}
    {"if": [{"when": Cond, "then": Expr}, ...], "else": Expr}

Conditions (``Cond``)::

    {"left": Expr, "is": "eq" | "ne" | "gt" | "gte" | "lt" | "lte", "right": Expr}
    {"left": Expr, "is": "in" | "not_in", "values": ["a", "b"]}
    {"left": Expr, "is": "blank" | "not_blank"}
    {"all": [Cond, ...]}, {"any": [Cond, ...]}, {"not": Cond}

As in a spreadsheet, a blank counts as 0 in arithmetic, and dividing by 0 gives a blank.
This module checks a rule's shape and works out values in Python (for filled-in values
at save time); ``apps.storage.computed`` turns the same rules into SQL for live ones.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Any

MAX_DEPTH = 8
MAX_NODES = 120
MAX_ARGS = 12
MAX_CASES = 12
MAX_VALUES = 50

ARITHMETIC = {"+", "-", "*", "/", "min", "max"}
COMPARE = {"eq", "ne", "gt", "gte", "lt", "lte"}
MEMBERSHIP = {"in", "not_in"}
BLANK = {"blank", "not_blank"}
AGGREGATES = ("sum", "count", "avg", "min", "max", "latest")

SYMBOLS = {"+": "+", "-": "−", "*": "×", "/": "÷"}
WORDS = {
    "eq": "is",
    "ne": "is not",
    "gt": "is more than",
    "gte": "is at least",
    "lt": "is less than",
    "lte": "is at most",
    "in": "is one of",
    "not_in": "is not one of",
    "blank": "is blank",
    "not_blank": "is filled in",
}


class RuleShapeError(ValueError):
    """A rule that isn't well formed. The message is safe to show."""


@dataclass(frozen=True)
class Ref:
    field: str
    via: str | None = None


# Shape


def check_shape(expr: Any) -> None:
    """Raise RuleShapeError unless ``expr`` is a well-formed expression."""
    counter = [0]
    _expr_shape(expr, 0, counter)


def check_cond_shape(cond: Any) -> None:
    counter = [0]
    _cond_shape(cond, 0, counter)


def _bump(depth: int, counter: list[int]) -> None:
    counter[0] += 1
    if counter[0] > MAX_NODES:
        raise RuleShapeError(f"a rule can have at most {MAX_NODES} parts")
    if depth > MAX_DEPTH:
        raise RuleShapeError(f"a rule can nest at most {MAX_DEPTH} levels")


def _keys(node: dict, allowed: set[str], required: set[str]) -> None:
    extra = set(node) - allowed
    missing = required - set(node)
    if extra or missing:
        raise RuleShapeError(f"unexpected rule part: {sorted(extra or missing)}")


def _expr_shape(node: Any, depth: int, counter: list[int]) -> None:
    _bump(depth, counter)
    if not isinstance(node, dict):
        raise RuleShapeError("each part of a rule must be an object")
    if "number" in node:
        _keys(node, {"number"}, {"number"})
        value = node["number"]
        if not isinstance(value, str):
            raise RuleShapeError("a number must be written as a string")
        try:
            Decimal(value)
        except InvalidOperation:
            raise RuleShapeError(f"'{value}' is not a number") from None
    elif "text" in node:
        _keys(node, {"text"}, {"text"})
        if not isinstance(node["text"], str) or len(node["text"]) > 200:
            raise RuleShapeError("a text value must be a short string")
    elif "field" in node:
        _keys(node, {"field", "via"}, {"field"})
        if not isinstance(node["field"], str) or not isinstance(node.get("via", ""), str):
            raise RuleShapeError("a field reference names field IDs")
    elif "op" in node:
        op = node["op"]
        if op == "round":
            _keys(node, {"op", "args", "places"}, {"op", "args", "places"})
            places = node["places"]
            if not isinstance(places, int) or isinstance(places, bool) or not 0 <= places <= 10:
                raise RuleShapeError("round needs 0 to 10 places")
            if not isinstance(node["args"], list) or len(node["args"]) != 1:
                raise RuleShapeError("round takes one value")
        elif op in ARITHMETIC:
            _keys(node, {"op", "args"}, {"op", "args"})
            args = node["args"]
            if not isinstance(args, list) or not 2 <= len(args) <= MAX_ARGS:
                raise RuleShapeError(f"'{op}' takes 2 to {MAX_ARGS} values")
        else:
            raise RuleShapeError(f"unknown operation '{op}'")
        for arg in node["args"]:
            _expr_shape(arg, depth + 1, counter)
    elif "if" in node:
        _keys(node, {"if", "else"}, {"if", "else"})
        cases = node["if"]
        if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
            raise RuleShapeError(f"a condition rule needs 1 to {MAX_CASES} cases")
        for case in cases:
            if not isinstance(case, dict):
                raise RuleShapeError("each case must be an object")
            _keys(case, {"when", "then"}, {"when", "then"})
            _cond_shape(case["when"], depth + 1, counter)
            _expr_shape(case["then"], depth + 1, counter)
        _expr_shape(node["else"], depth + 1, counter)
    else:
        raise RuleShapeError("unknown rule part")


def _cond_shape(node: Any, depth: int, counter: list[int]) -> None:
    _bump(depth, counter)
    if not isinstance(node, dict):
        raise RuleShapeError("a condition must be an object")
    if "all" in node or "any" in node:
        key = "all" if "all" in node else "any"
        _keys(node, {key}, {key})
        parts = node[key]
        if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_ARGS:
            raise RuleShapeError(f"'{key}' needs 1 to {MAX_ARGS} conditions")
        for part in parts:
            _cond_shape(part, depth + 1, counter)
    elif "not" in node:
        _keys(node, {"not"}, {"not"})
        _cond_shape(node["not"], depth + 1, counter)
    else:
        test = node.get("is")
        if test in COMPARE:
            _keys(node, {"left", "is", "right"}, {"left", "is", "right"})
            _expr_shape(node["right"], depth + 1, counter)
        elif test in MEMBERSHIP:
            _keys(node, {"left", "is", "values"}, {"left", "is", "values"})
            values = node["values"]
            if not isinstance(values, list) or not 1 <= len(values) <= MAX_VALUES:
                raise RuleShapeError(f"'{test}' needs 1 to {MAX_VALUES} values")
            if not all(isinstance(v, str) for v in values):
                raise RuleShapeError("values to match must be strings")
        elif test in BLANK:
            _keys(node, {"left", "is"}, {"left", "is"})
        else:
            raise RuleShapeError(f"unknown test '{test}'")
        _expr_shape(node["left"], depth + 1, counter)


# Walking


def refs(expr: dict | None) -> Iterator[Ref]:
    """Every field an expression reads."""
    if expr is None:
        return
    if "field" in expr:
        yield Ref(expr["field"], expr.get("via"))
    for arg in expr.get("args", []):
        yield from refs(arg)
    if "if" in expr:
        for case in expr["if"]:
            yield from cond_refs(case["when"])
            yield from refs(case["then"])
        yield from refs(expr["else"])


def cond_refs(cond: dict | None) -> Iterator[Ref]:
    if cond is None:
        return
    for key in ("all", "any"):
        for part in cond.get(key, []):
            yield from cond_refs(part)
    if "not" in cond:
        yield from cond_refs(cond["not"])
    if "left" in cond:
        yield from refs(cond["left"])
    if "right" in cond:
        yield from refs(cond["right"])


def results(expr: dict) -> Iterator[dict]:
    """The leaves an expression can give back (for an ``if``, each branch)."""
    if "if" in expr:
        for case in expr["if"]:
            yield from results(case["then"])
        yield from results(expr["else"])
    else:
        yield expr


def is_numeric(expr: dict, numeric_ref: Callable[[Ref], bool]) -> bool:
    """Whether ``expr`` gives a number (otherwise text)."""
    if "number" in expr or "op" in expr:
        return True
    if "text" in expr:
        return False
    if "field" in expr:
        return numeric_ref(Ref(expr["field"], expr.get("via")))
    return all(is_numeric(leaf, numeric_ref) for leaf in results(expr))


# Plain words


def describe(expr: dict, name: Callable[[Ref], str], option: Callable[[str], str] = str) -> str:
    """A rule in plain words, for review screens and field descriptions."""
    if "number" in expr:
        return _plain_number(expr["number"])
    if "text" in expr:
        return f"“{option(expr['text'])}”"
    if "field" in expr:
        return name(Ref(expr["field"], expr.get("via")))
    if "op" in expr:
        op = expr["op"]
        parts = [describe(a, name, option) for a in expr["args"]]
        if op == "round":
            return f"{parts[0]}, rounded to {expr['places']} places"
        if op in ("min", "max"):
            word = "the smaller" if op == "min" else "the larger"
            return f"{word} of {', '.join(parts)}"
        wrapped = [
            f"({p})" if "op" in a and a["op"] in ARITHMETIC and a["op"] != op else p
            for a, p in zip(expr["args"], parts, strict=True)
        ]
        return f" {SYMBOLS[op]} ".join(wrapped)
    cases = [
        f"{describe(c['then'], name, option)} when {describe_cond(c['when'], name, option)}"
        for c in expr["if"]
    ]
    return "; ".join(cases) + f"; otherwise {describe(expr['else'], name, option)}"


def describe_cond(cond: dict, name: Callable[[Ref], str], option: Callable[[str], str]) -> str:
    if "all" in cond or "any" in cond:
        key = "all" if "all" in cond else "any"
        joiner = " and " if key == "all" else " or "
        return joiner.join(describe_cond(p, name, option) for p in cond[key])
    if "not" in cond:
        return f"not ({describe_cond(cond['not'], name, option)})"
    left = describe(cond["left"], name, option)
    test = cond["is"]
    if test in COMPARE:
        return f"{left} {WORDS[test]} {describe(cond['right'], name, option)}"
    if test in MEMBERSHIP:
        values = ", ".join(f"“{option(v)}”" for v in cond["values"])
        return f"{left} {WORDS[test]} {values}"
    return f"{left} {WORDS[test]}"


def _plain_number(value: str) -> str:
    d = Decimal(value)
    return f"{d:,.0f}" if d == d.to_integral_value() else f"{d:,}"


# Working out values in Python (filled-in values, previews and the data check)


Lookup = Callable[[Ref], Any]


def evaluate(expr: dict, lookup: Lookup) -> Decimal | str | None:
    """Work out ``expr``. ``lookup`` gives each field's stored value (or None)."""
    if "number" in expr:
        return Decimal(expr["number"])
    if "text" in expr:
        return expr["text"]
    if "field" in expr:
        return _as_value(lookup(Ref(expr["field"], expr.get("via"))))
    if "op" in expr:
        op = expr["op"]
        values = [_as_number(evaluate(a, lookup)) for a in expr["args"]]
        if op == "round":
            v = values[0]
            return v.quantize(Decimal(1).scaleb(-expr["places"])) if v is not None else None
        nums = [v if v is not None else Decimal(0) for v in values]
        if op == "+":
            return sum(nums, Decimal(0))
        if op == "-":
            result = nums[0]
            for v in nums[1:]:
                result -= v
            return result
        if op == "*":
            result = Decimal(1)
            for v in nums:
                result *= v
            return result
        if op == "/":
            result = nums[0]
            try:
                for v in nums[1:]:
                    if v == 0:
                        return None
                    result /= v
            except (DivisionByZero, InvalidOperation):
                return None
            return result
        return min(nums) if op == "min" else max(nums)
    for case in expr["if"]:
        if test(case["when"], lookup):
            return evaluate(case["then"], lookup)
    return evaluate(expr["else"], lookup)


def test(cond: dict, lookup: Lookup) -> bool:
    if "all" in cond:
        return all(test(p, lookup) for p in cond["all"])
    if "any" in cond:
        return any(test(p, lookup) for p in cond["any"])
    if "not" in cond:
        return not test(cond["not"], lookup)
    left = evaluate(cond["left"], lookup)
    kind = cond["is"]
    if kind == "blank":
        return left is None or left == ""
    if kind == "not_blank":
        return not (left is None or left == "")
    if kind in MEMBERSHIP:
        found = left is not None and _text(left) in {v.strip().lower() for v in cond["values"]}
        return found if kind == "in" else not found
    right = evaluate(cond["right"], lookup)
    a, b = _as_number(left), _as_number(right)
    if a is not None and b is not None:
        pair: tuple[Any, Any] = (a, b)
    else:
        if kind in ("eq", "ne"):
            same = left is not None and right is not None and _text(left) == _text(right)
            return same if kind == "eq" else not same
        if left is None or right is None:
            return False
        pair = (_text(left), _text(right))
    x, y = pair
    return {
        "eq": x == y,
        "ne": x != y,
        "gt": x > y,
        "gte": x >= y,
        "lt": x < y,
        "lte": x <= y,
    }[kind]


def _as_value(value: Any) -> Decimal | str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float | Decimal):
        return Decimal(str(value))
    return str(value)


def _as_number(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None


def _text(value: Any) -> str:
    return str(value).strip().lower()
