"""Spreadsheet formulas as worked-out field rules (ADR-32). Formulas are read, never run.

A column whose cells hold a formula is the owner telling us how that value is worked out.
This module reads the formula text of one cell (the first data row of the column) and turns
the common shapes into a rule written in column names, which the design step then turns
into an SSD rule with real table, field and link IDs:

* arithmetic on the same row: ``=G2*H2*(1-I2)``, ``=IF(J2>0,K2/J2,0)``, ``=ROUND(...)``
* conditions: ``=IF(I2<=J2,"Reorder Needed","In Stock")``, nested IFs, AND/OR/NOT
* a value from another sheet's matching row: ``INDEX(S!L:L,MATCH(D2,S!C:C,0))``, VLOOKUP
* totals of another sheet's rows that match this one: SUMIF(S), COUNTIF(S), AVERAGEIF(S),
  with extra conditions such as ``"<>Cancelled"``

Anything else (other rows, text joining, dates, volatile functions) is left alone: the column
stays a typed-in field and the review lists it. Nothing here knows any business words.
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


class Untranslatable(Exception):
    """A formula shape we don't turn into a rule. The message says why, in plain words."""


# --- Reading the formula ------------------------------------------------------------------------

_SHEET = r"(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!"
_CELL = r"\$?[A-Z]{1,3}\$?\d+"
_COLS = r"\$?[A-Z]{1,3}:\$?[A-Z]{1,3}"
_TOKEN = re.compile(
    rf"""
    (?P<ws>\s+)
  | (?P<string>"(?:[^"]|"")*")
  | (?P<ref>(?:{_SHEET})?(?:{_CELL}(?::{_CELL})?|{_COLS}))(?![\w(])
  | (?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<func>[A-Za-z_][\w.]*)\s*\(
  | (?P<bool>TRUE|FALSE)\b
  | (?P<op><=|>=|<>|[-+*/^&=<>%(),;])
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class Token:
    kind: str
    text: str


def tokenize(text: str) -> list[Token]:
    if not text.startswith("="):
        raise Untranslatable("not a formula")
    body = text[1:]
    tokens: list[Token] = []
    pos = 0
    while pos < len(body):
        m = _TOKEN.match(body, pos)
        if m is None:
            raise Untranslatable("it uses something we can't read")
        pos = m.end()
        kind = m.lastgroup or ""
        if kind == "ws":
            continue
        value = m.group(kind)
        if kind == "func":
            value = value.rstrip("( \t").upper()
        tokens.append(Token(kind, value))
    return tokens


@dataclass(frozen=True)
class Ref:
    sheet: str | None
    col: str  # letters, e.g. "G"
    row: int | None  # None for a whole column
    col2: str | None = None  # a range's last column
    row2: int | None = None

    @property
    def is_range(self) -> bool:
        return self.col2 is not None


def parse_ref(text: str) -> Ref:
    sheet = None
    if "!" in text:
        sheet_part, text = text.rsplit("!", 1)
        sheet = sheet_part[1:-1].replace("''", "'") if sheet_part.startswith("'") else sheet_part
    text = text.replace("$", "")
    if ":" in text:
        a, b = text.split(":")
        ca, ra = _split_cell(a)
        cb, rb = _split_cell(b)
        return Ref(sheet, ca, ra, cb, rb)
    col, row = _split_cell(text)
    return Ref(sheet, col, row)


def _split_cell(text: str) -> tuple[str, int | None]:
    m = re.fullmatch(r"([A-Z]{1,3})(\d*)", text)
    if m is None:  # pragma: no cover - the tokenizer only lets these through
        raise Untranslatable("a cell reference we can't read")
    return m.group(1), int(m.group(2)) if m.group(2) else None


class _Parser:
    """Recursive descent over the usual spreadsheet precedence."""

    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self, text: str | None = None) -> Token:
        token = self.peek()
        if token is None or (text is not None and token.text != text):
            raise Untranslatable("the formula is incomplete")
        self.pos += 1
        return token

    def parse(self) -> Any:
        node = self.compare()
        if self.peek() is not None:
            raise Untranslatable("the formula has parts we can't read")
        return node

    def _arg(self) -> Any:
        """One function argument; a left-out one (``XLOOKUP(a,b,c,,0,-1)``) is empty."""
        nxt = self.peek()
        if nxt is not None and nxt.text in (",", ";", ")"):
            return ("empty",)
        return self.compare()

    def compare(self) -> Any:
        node = self.concat()
        while (t := self.peek()) and t.kind == "op" and t.text in ("=", "<>", "<", ">", "<=", ">="):
            self.pos += 1
            node = ("cmp", t.text, node, self.concat())
        return node

    def concat(self) -> Any:
        node = self.additive()
        while (t := self.peek()) and t.text == "&":
            self.pos += 1
            node = ("bin", "&", node, self.additive())
        return node

    def additive(self) -> Any:
        node = self.multiplicative()
        while (t := self.peek()) and t.kind == "op" and t.text in ("+", "-"):
            self.pos += 1
            node = ("bin", t.text, node, self.multiplicative())
        return node

    def multiplicative(self) -> Any:
        node = self.power()
        while (t := self.peek()) and t.kind == "op" and t.text in ("*", "/"):
            self.pos += 1
            node = ("bin", t.text, node, self.power())
        return node

    def power(self) -> Any:
        node = self.unary()
        while (t := self.peek()) and t.text == "^":
            self.pos += 1
            node = ("bin", "^", node, self.unary())
        return node

    def unary(self) -> Any:
        t = self.peek()
        if t is not None and t.kind == "op" and t.text in ("-", "+"):
            self.pos += 1
            inner = self.unary()
            return ("neg", inner) if t.text == "-" else inner
        node = self.primary()
        while (t := self.peek()) and t.text == "%":
            self.pos += 1
            node = ("bin", "/", node, ("num", "100"))
        return node

    def primary(self) -> Any:
        t = self.take()
        if t.kind == "number":
            return ("num", t.text)
        if t.kind == "string":
            return ("str", t.text[1:-1].replace('""', '"'))
        if t.kind == "bool":
            return ("bool", t.text == "TRUE")
        if t.kind == "ref":
            return ("ref", parse_ref(t.text))
        if t.kind == "func":
            args: list[Any] = []
            if self.peek() is not None and self.peek().text != ")":  # type: ignore[union-attr]
                args.append(self._arg())
                while self.peek() is not None and self.peek().text in (",", ";"):  # type: ignore[union-attr]
                    self.pos += 1
                    args.append(self._arg())
            self.take(")")
            if t.text.upper() in ("TRUE", "FALSE") and not args:
                # TRUE() and FALSE(): how LibreOffice and some exports write the values.
                return ("bool", t.text.upper() == "TRUE")
            return ("func", t.text, args)
        if t.text == "(":
            node = self.compare()
            self.take(")")
            return node
        raise Untranslatable("the formula has parts we can't read")


def parse(text: str) -> Any:
    return _Parser(tokenize(text)).parse()


# --- Turning it into a rule (in column names) -------------------------------------------------


@dataclass
class Context:
    sheet: str  # the sheet the formula is on
    row: int  # the row it was written for
    # Per sheet: column letters -> header.
    letters: dict[str, dict[str, str]]
    # The formula's table is split out of its sheet (one record per distinct name), so a
    # total over that same sheet's rows is a total of the records that link to it.
    split: bool = False


_COMPARE = {"=": "eq", "<>": "ne", "<": "lt", ">": "gt", "<=": "lte", ">=": "gte"}
_AGG = {
    "SUMIF": "sum",
    "SUMIFS": "sum",
    "COUNTIF": "count",
    "COUNTIFS": "count",
    "AVERAGEIF": "avg",
    "AVERAGEIFS": "avg",
    "MAXIFS": "max",
    "MINIFS": "min",
}


def translate(text: str, ctx: Context) -> dict[str, Any]:
    """A formula as a rule in column names, or raise Untranslatable.

    The result is ``{"kind": "formula", "expr": ...}`` (row arithmetic and conditions, with
    ``{"col": header}`` for this row's cells and ``{"col": header, "lookup": {...}}`` for a
    value from another sheet's matching row) or ``{"kind": "total", ...}``.
    """
    node = _strip_noise(parse(text))
    if node[0] == "func" and node[1] in _AGG:
        return _total(node, ctx)
    if node[0] == "func" and node[1] == "XLOOKUP" and _last_to_first(node[2]):
        return _latest(node[2], ctx)
    return {"kind": "formula", "expr": _expr(node, ctx)}


def _strip_noise(node: Any) -> Any:
    """``1*X``, ``X*1``, ``+X`` and ``IFERROR(X, ...)`` read as ``X``."""
    if node[0] == "bin" and node[1] == "*":
        if node[2] == ("num", "1"):
            return _strip_noise(node[3])
        if node[3] == ("num", "1"):
            return _strip_noise(node[2])
    if node[0] == "func" and node[1] in ("IFERROR", "IFNA") and node[2]:
        return _strip_noise(node[2][0])
    return node


def _header(ctx: Context, sheet: str | None, col: str) -> str:
    name = sheet or ctx.sheet
    header = ctx.letters.get(name, {}).get(col)
    if header is None:
        raise Untranslatable(f"it reads column {col} of {name}, which has no name")
    return header


def _expr(node: Any, ctx: Context) -> dict[str, Any]:
    node = _strip_noise(node)
    kind = node[0]
    if kind == "num":
        return {"number": node[1]}
    if kind == "str":
        return {"text": node[1]}
    if kind == "bool":
        raise Untranslatable("it gives true or false")
    if kind == "neg":
        return {"op": "-", "args": [{"number": "0"}, _expr(node[1], ctx)]}
    if kind == "ref":
        ref: Ref = node[1]
        if ref.is_range:
            raise Untranslatable("it reads a range of cells")
        if ref.sheet not in (None, ctx.sheet):
            raise Untranslatable("it reads a single cell on another sheet")
        if ref.row != ctx.row:
            raise Untranslatable("it reads another row")
        return {"col": _header(ctx, None, ref.col)}
    if kind == "bin":
        op = node[1]
        if op in ("&", "^"):
            raise Untranslatable("it joins text or raises to a power")
        left, right = _expr(node[2], ctx), _expr(node[3], ctx)
        args: list[dict[str, Any]] = []
        for side in (left, right):
            # a+b+c and a*b*c read as one step, as people write them.
            if op in ("+", "*") and side.get("op") == op:
                args.extend(side["args"])
            else:
                args.append(side)
        return {"op": op, "args": args}
    if kind == "cmp":
        raise Untranslatable("it gives true or false")
    if kind == "func":
        return _func(node[1], node[2], ctx)
    raise Untranslatable("the formula has parts we can't read")  # pragma: no cover


def _func(name: str, args: list[Any], ctx: Context) -> dict[str, Any]:
    if name == "IF":
        if len(args) not in (2, 3):
            raise Untranslatable("an IF needs a condition and two values")
        otherwise = args[2] if len(args) == 3 else ("num", "0")
        cases = [{"when": _cond(args[0], ctx), "then": _expr(args[1], ctx)}]
        rest = _expr(otherwise, ctx)
        if "if" in rest and len(cases) + len(rest["if"]) <= 12:
            return {"if": cases + rest["if"], "else": rest["else"]}
        return {"if": cases, "else": rest}
    if name == "ROUND" and len(args) == 2 and args[1][0] == "num":
        places = int(Decimal(args[1][1]))
        if not 0 <= places <= 10:
            raise Untranslatable("it rounds to an unusual number of places")
        return {"op": "round", "args": [_expr(args[0], ctx)], "places": places}
    if name in ("MIN", "MAX") and len(args) >= 2:
        return {"op": name.lower(), "args": [_expr(a, ctx) for a in args]}
    if name == "SUM" and len(args) >= 2 and all(a[0] != "ref" or not a[1].is_range for a in args):
        return {"op": "+", "args": [_expr(a, ctx) for a in args]}
    if name == "INDEX" and len(args) == 2 and args[1][0] == "func" and args[1][1] == "MATCH":
        value, (_m, _n, match_args) = args[0], args[1]
        if value[0] != "ref" or len(match_args) not in (2, 3):
            raise Untranslatable("a lookup we can't read")
        if len(match_args) == 3 and match_args[2] != ("num", "0"):
            raise Untranslatable("a lookup that isn't an exact match")
        key = match_args[1]
        if key[0] != "ref":
            raise Untranslatable("a lookup we can't read")
        return _lookup(value[1], key[1], match_args[0], ctx)
    if name == "VLOOKUP" and len(args) == 4 and args[1][0] == "ref" and args[2][0] == "num":
        if args[3] not in (("bool", False), ("num", "0")):
            raise Untranslatable("a lookup that isn't an exact match")
        table: Ref = args[1][1]
        offset = int(Decimal(args[2][1])) - 1
        value_col = _shift(table.col, offset)
        return _lookup(
            Ref(table.sheet, value_col, None), Ref(table.sheet, table.col, None), args[0], ctx
        )
    if name == "XLOOKUP" and 3 <= len(args) <= 6:
        if _last_to_first(args):
            raise Untranslatable("it reads the latest row inside a bigger formula")
        if len(args) >= 5 and args[4] not in (("empty",), ("num", "0")):
            raise Untranslatable("a lookup that isn't an exact match")
        if args[1][0] != "ref" or args[2][0] != "ref":
            raise Untranslatable("a lookup we can't read")
        return _lookup(args[2][1], args[1][1], args[0], ctx)
    if name in _AGG:
        raise Untranslatable("it adds up other rows inside a bigger formula")
    raise Untranslatable(f"it uses {name}, which we don't turn into a rule yet")


def _shift(col: str, offset: int) -> str:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    n += offset
    out = ""
    while n:
        n, rest = divmod(n - 1, 26)
        out = chr(65 + rest) + out
    return out


def _lookup(value: Ref, key: Ref, match: Any, ctx: Context) -> dict[str, Any]:
    sheet = value.sheet or ctx.sheet
    if (key.sheet or ctx.sheet) != sheet or sheet == ctx.sheet:
        raise Untranslatable("a lookup on the same sheet")
    own = _expr(match, ctx)
    if "col" not in own or "lookup" in own:
        raise Untranslatable("a lookup by something other than a column of this row")
    return {
        "col": _header(ctx, sheet, value.col),
        "lookup": {"sheet": sheet, "key": _header(ctx, sheet, key.col), "match": own["col"]},
    }


def _last_to_first(args: list[Any]) -> bool:
    return len(args) == 6 and args[5] in (("neg", ("num", "1")), ("num", "-1"))


def _latest(args: list[Any], ctx: Context) -> dict[str, Any]:
    """``XLOOKUP(A2, Sales!B:B, Sales!C:C, , 0, -1)``: the last matching row's value."""
    value, keys, results, _missing, mode, _search = args
    if mode not in (("empty",), ("num", "0")):
        raise Untranslatable("a lookup that isn't an exact match")
    if keys[0] != "ref" or results[0] != "ref":
        raise Untranslatable("a lookup we can't read")
    sheet = keys[1].sheet or ctx.sheet
    if (results[1].sheet or ctx.sheet) != sheet or sheet == ctx.sheet:
        raise Untranslatable("a lookup on the same sheet")
    own = _expr(value, ctx)
    if "col" not in own or "lookup" in own:
        raise Untranslatable("a lookup by something other than a column of this row")
    return {
        "kind": "total",
        "sheet": sheet,
        "agg": "latest",
        "key": _header(ctx, sheet, keys[1].col),
        "match": own["col"],
        "of": {"col": _header(ctx, sheet, results[1].col)},
    }


def _cond(node: Any, ctx: Context) -> dict[str, Any]:
    node = _strip_noise(node)
    if node[0] == "func" and node[1] in ("AND", "OR") and node[2]:
        key = "all" if node[1] == "AND" else "any"
        return {key: [_cond(a, ctx) for a in node[2]]}
    if node[0] == "func" and node[1] == "NOT" and len(node[2]) == 1:
        return {"not": _cond(node[2][0], ctx)}
    if node[0] == "func" and node[1] == "ISBLANK" and len(node[2]) == 1:
        return {"left": _expr(node[2][0], ctx), "is": "blank"}
    if node[0] != "cmp":
        # IF(J2, ...) means "J2 is not zero or blank".
        return {
            "all": [
                {"left": _expr(node, ctx), "is": "not_blank"},
                {"left": _expr(node, ctx), "is": "ne", "right": {"number": "0"}},
            ]
        }
    op, left, right = node[1], node[2], node[3]
    if right == ("str", "") and op in ("=", "<>"):
        return {"left": _expr(left, ctx), "is": "blank" if op == "=" else "not_blank"}
    return {"left": _expr(left, ctx), "is": _COMPARE[op], "right": _expr(right, ctx)}


def _total(node: Any, ctx: Context) -> dict[str, Any]:
    name, args = node[1], node[2]
    agg = _AGG[name]
    if name in ("SUMIF", "AVERAGEIF"):
        if len(args) not in (2, 3):
            raise Untranslatable(f"a {name} we can't read")
        sum_range = args[2] if len(args) == 3 else args[0]
        pairs = [(args[0], args[1])]
    elif name == "COUNTIF":
        if len(args) != 2:
            raise Untranslatable("a COUNTIF we can't read")
        sum_range, pairs = None, [(args[0], args[1])]
    else:
        start = 0 if name == "COUNTIFS" else 1
        if (len(args) - start) % 2 or len(args) - start < 2:
            raise Untranslatable(f"a {name} we can't read")
        sum_range = None if name == "COUNTIFS" else args[0]
        pairs = [(args[i], args[i + 1]) for i in range(start, len(args), 2)]

    sheet: str | None = None
    key: str | None = None
    match: str | None = None
    where: list[dict[str, Any]] = []
    for crit_range, crit in pairs:
        if crit_range[0] != "ref" or not crit_range[1].is_range:
            raise Untranslatable("a total over something other than a column")
        ref: Ref = crit_range[1]
        here = ref.sheet or ctx.sheet
        if sheet not in (None, here):
            raise Untranslatable("a total over two sheets")
        sheet = here
        header = _header(ctx, here, ref.col)
        if crit[0] == "ref" and not crit[1].is_range and crit[1].sheet in (None, ctx.sheet):
            if key is not None:
                raise Untranslatable("a total matched on two columns")
            if crit[1].row != ctx.row:
                raise Untranslatable("a total matched on another row")
            key, match = header, _header(ctx, None, crit[1].col)
        elif crit[0] in ("str", "num"):
            where.append(_criterion(header, crit))
        else:
            raise Untranslatable("a total with a condition we can't read")
    if sheet is None or key is None or match is None:
        raise Untranslatable("a total that isn't matched to this row")
    if sheet == ctx.sheet and not ctx.split:
        raise Untranslatable("a total over the same sheet")
    rule: dict[str, Any] = {"kind": "total", "sheet": sheet, "agg": agg, "key": key, "match": match}
    if sum_range is not None:
        if sum_range[0] != "ref" or (sum_range[1].sheet or ctx.sheet) != sheet:
            raise Untranslatable("a total of a column on another sheet")
        rule["of"] = {"col": _header(ctx, sheet, sum_range[1].col)}
    if where:
        rule["where"] = where[0] if len(where) == 1 else {"all": where}
    return rule


_CRITERION = re.compile(r"^(<>|>=|<=|=|<|>)?(.*)$", re.DOTALL)


def _criterion(header: str, crit: Any) -> dict[str, Any]:
    if crit[0] == "num":
        return {"left": {"col": header}, "is": "eq", "right": {"number": crit[1]}}
    m = _CRITERION.match(crit[1])
    op, value = (m.group(1) or "="), m.group(2)  # type: ignore[union-attr]
    if "*" in value or "?" in value:
        raise Untranslatable("a total with a wildcard condition")
    if value == "":
        return {"left": {"col": header}, "is": "blank" if op == "=" else "not_blank"}
    try:
        Decimal(value)
        right: dict[str, Any] = {"number": value}
    except InvalidOperation:
        right = {"text": value}
    return {"left": {"col": header}, "is": _COMPARE[op], "right": right}


def translate_named(
    text: str,
    sheet: str,
    letters: dict[str, dict[str, str]],
    *,
    aliases: dict[str, str] | None = None,
    field_names: dict[str, dict[str, str]] | None = None,
    split: bool = False,
) -> dict[str, Any]:
    """A formula written in column names (``=[Qty]*[Unit price]``, ``Sales![Amount]``), as
    the design step's AI writes them, read like any spreadsheet formula.

    A sheet may be named in any case, or by the label of a table read from it (``aliases``:
    plain label -> sheet), as the AI often names "appointments" Appointments. ``split``: the
    formula's table is split out of ``sheet`` (one record per distinct name), so a column
    named with its sheet (``Appointments![Total]``) means that sheet's rows, not this
    record's own value. ``field_names``: a column may also be named by a field's label
    (``Sales![Customer]`` for the column "Cust Name"), per table label ("" for the
    formula's own table): plain label -> {plain field label: column header}."""
    columns = {name: {h: c for c, h in cols.items()} for name, cols in letters.items()}
    by_plain = {_plain(name): name for name in columns}
    aliases = {_plain(k): v for k, v in (aliases or {}).items()}
    field_names = {
        _plain(k): {_plain(f): h for f, h in v.items()} for k, v in (field_names or {}).items()
    }

    def column_of(target: str, header: str) -> str | None:
        found = columns.get(target, {})
        if header in found:
            return found[header]
        return next((c for h, c in found.items() if _plain(h) == _plain(header)), None)

    def sheet_named(name: str) -> str:
        if name in columns:
            return name
        return by_plain.get(_plain(name)) or aliases.get(_plain(name)) or name

    def cell(m: re.Match) -> str:
        target = m.group("sheet")
        header = m.group("header").replace("]]", "]")
        written = ""
        if target:
            target = target[:-1].strip()
            if target.startswith("'"):
                target = target[1:-1].replace("''", "'")
            written = target
            target = sheet_named(target)
        col = column_of(target or sheet, header)
        if col is None:
            named = field_names.get(_plain(written), {}).get(_plain(header))
            col = column_of(target or sheet, named) if named else None
        if col is None:
            raise Untranslatable(f"it names a column '{header}' that isn't there")
        if target and (target != sheet or split):
            quoted = "'" + target.replace("'", "''") + "'"
            return f"{quoted}!${col}:${col}"
        return f"{col}2"

    parts = re.split(r'("(?:[^"]|"")*")', text.strip())
    body = "".join(p if p.startswith('"') else _NAMED.sub(cell, p) for p in parts)
    if not body.startswith("="):
        body = "=" + body
    return translate(body, Context(sheet, 2, letters, split))


_NAMED = re.compile(r"(?P<sheet>'(?:[^']|'')+'!|[A-Za-z_][\w. ]*!)?\[(?P<header>(?:[^\]]|\]\])+)\]")


def _plain(text: str) -> str:
    return re.sub(r"[\s._-]+", " ", text.casefold()).strip()


# --- Showing it ---------------------------------------------------------------------------------

_READABLE_REF = re.compile(
    rf"(?P<sheet>{_SHEET})?(?P<a>{_CELL}|\$?[A-Z]{{1,3}})(?::(?P<b>{_CELL}|\$?[A-Z]{{1,3}}))?(?![\w(])"
)


def readable(text: str, sheet: str, letters: dict[str, dict[str, str]]) -> str:
    """A formula with cell references written as column names, for people and the design
    step: ``=G2*H2`` -> ``=[Quantity]*[Unit price]``; another sheet as ``Sheet![Column]``."""

    def name(m: re.Match) -> str:
        raw_sheet = m.group("sheet")
        target = sheet
        if raw_sheet:
            s = raw_sheet[:-1]
            target = s[1:-1].replace("''", "'") if s.startswith("'") else s
        col = re.sub(r"[$\d]", "", m.group("a"))
        header = letters.get(target, {}).get(col)
        if header is None:
            return m.group(0)
        return f"{target}![{header}]" if raw_sheet and target != sheet else f"[{header}]"

    parts = re.split(r'("(?:[^"]|"")*")', text)
    return "".join(p if p.startswith('"') else _READABLE_REF.sub(name, p) for p in parts)
