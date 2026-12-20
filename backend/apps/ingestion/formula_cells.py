"""Work out formula cells a workbook saved no result for (ADR-32).

A workbook written by a program, or saved without recalculating, has formulas but no saved
results, so its formula columns read as empty. Each such cell is worked out from its own
formula, the way the spreadsheet would show it. The formula text is read into a tree
(``formulas.parse``) and worked out here over the file's own cells: numbers, text, dates and
yes/no values, with a fixed list of everyday spreadsheet functions. Nothing is ever run as
code. Cells that read other formula cells wait for them (a few passes), and a formula that
uses something not on the list leaves its cell empty, as before.

Every row uses its own formula, so a column whose formula differs from row to row (a
different quantity of material per product) gets the right value on every row.
Nothing here knows any business words.
"""

import math
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from .formulas import Ref, Untranslatable, parse

PASSES = 8
PLACES = Decimal("1e-10")
_EPOCH = date(1899, 12, 30)  # spreadsheet day 0, for numbers used as dates
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$")


class Pending(Exception):
    """The formula reads a cell that is still waiting to be worked out."""


class CantWorkOut(Exception):
    """The formula uses something we don't work out (an unknown function, an error)."""


def work_out_formula_cells(sheets: list[Any]) -> int:
    """Fill empty formula cells in ``sheets`` (SheetData, changed in place). Returns how
    many cells were filled."""
    book = _Book(sheets)
    todo: list[tuple[Any, int, int, int, Any]] = []
    for sheet in sheets:
        index = {row.number: i for i, row in enumerate(sheet.rows)}
        for header, formula in sheet.formulas.items():
            c = sheet.headers.index(header)
            for number, text in formula.per_row.items():
                i = index.get(number)
                if i is None or sheet.rows[i].get(c).strip():
                    continue  # a totals row, or the file saved a result
                book.pending.add((sheet.name, c, number))
                try:
                    tree = parse(text)
                except (Untranslatable, ValueError, IndexError):
                    continue  # stays empty, and so does whatever reads it
                todo.append((sheet, c, i, number, tree))
    filled = 0
    for _ in range(PASSES):
        waiting = []
        for item in todo:
            sheet, c, i, number, tree = item
            try:
                value = _Eval(book, sheet.name, number).scalar(tree)
            except Pending:
                waiting.append(item)
                continue
            except (CantWorkOut, ArithmeticError, ValueError, TypeError, IndexError):
                value = None
            text = _text(value)
            if text:
                row = sheet.rows[i]
                while len(row.cells) <= c:
                    row.cells.append("")
                row.cells[c] = text
                filled += 1
            book.done(sheet.name, c, number)
        if not waiting or len(waiting) == len(todo):
            break
        todo = waiting
    return filled


# --- The workbook's cells -----------------------------------------------------------------------


class _Book:
    def __init__(self, sheets: list[Any]):
        self.sheets = {s.name.casefold(): s for s in sheets}
        self.pending: set[tuple[str, int, int]] = set()
        self._rows: dict[str, dict[int, Any]] = {}

    def done(self, sheet: str, col: int, number: int) -> None:
        self.pending.discard((sheet, col, number))

    def sheet(self, name: str) -> Any:
        found = self.sheets.get(name.casefold())
        if found is None:
            raise CantWorkOut(f"no sheet {name}")
        return found

    def rows(self, sheet: Any) -> dict[int, Any]:
        rows = self._rows.get(sheet.name)
        if rows is None:
            rows = {r.number: r for r in [*sheet.rows, *sheet.totals_rows]}
            self._rows[sheet.name] = rows
        return rows

    def column(self, sheet: Any, letters: str) -> int:
        header = sheet.letters.get(letters)
        if header is None:
            return -1
        return sheet.headers.index(header)

    def cell(self, sheet: Any, letters: str, number: int) -> Any:
        c = self.column(sheet, letters)
        if (sheet.name, c, number) in self.pending:
            raise Pending
        if number == sheet.header_row and c >= 0:
            return sheet.headers[c]
        row = self.rows(sheet).get(number)
        if row is None or c < 0:
            return None
        return typed(row.get(c))

    def numbers(self, sheet: Any, ref: Ref) -> list[int]:
        """The row numbers a range covers: a whole column is every data row."""
        if ref.row is None:
            return [r.number for r in sheet.rows]
        last = ref.row2 if ref.row2 is not None else ref.row
        lo, hi = min(ref.row, last), max(ref.row, last)
        return list(range(lo, hi + 1))


class _Range:
    """A block of cells: ``grid[row][col]``, row-major."""

    def __init__(self, grid: list[list[Any]]):
        self.grid = grid

    def flat(self) -> list[Any]:
        return [v for row in self.grid for v in row]

    def line(self) -> list[Any]:
        """A one-row or one-column range as a list."""
        if len(self.grid) == 1:
            return list(self.grid[0])
        return [row[0] if row else None for row in self.grid]


def _letters_between(a: str, b: str) -> list[str]:
    def num(s: str) -> int:
        n = 0
        for ch in s:
            n = n * 26 + ord(ch) - 64
        return n

    def let(n: int) -> str:
        out = ""
        while n:
            n, rest = divmod(n - 1, 26)
            out = chr(65 + rest) + out
        return out

    lo, hi = sorted((num(a), num(b)))
    return [let(n) for n in range(lo, hi + 1)]


# --- Values -------------------------------------------------------------------------------------


def typed(text: Any) -> Any:
    """A file cell as a number, date or text; blank is None."""
    from apps.ai.rule_check import cell_value

    if text is None:
        return None
    raw = str(text).strip()
    if not raw:
        return None
    if _ISO_DATE.match(raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return raw
    if _ISO_DATETIME.match(raw):
        try:
            return datetime.fromisoformat(raw.replace(" ", "T"))
        except ValueError:
            return raw
    if raw.upper() in ("TRUE", "FALSE"):
        return raw.upper() == "TRUE"
    return cell_value(raw)


def _num(v: Any) -> Decimal:
    if v is None or v == "":
        return Decimal(0)
    if isinstance(v, bool):
        return Decimal(int(v))
    if isinstance(v, Decimal):
        return v
    if isinstance(v, datetime):
        delta = v - datetime.combine(_EPOCH, datetime.min.time())
        return Decimal(delta.days) + Decimal(delta.seconds) / Decimal(86400)
    if isinstance(v, date):
        return Decimal((v - _EPOCH).days)
    if isinstance(v, int | float):
        return Decimal(str(v))
    value = typed(v)
    if isinstance(value, str):
        raise CantWorkOut("text used as a number")
    return _num(value)


def _str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, Decimal):
        return _text(v)
    if isinstance(v, datetime | date):
        return v.isoformat()
    return str(v)


def _bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        if v.upper() in ("TRUE", "FALSE"):
            return v.upper() == "TRUE"
        raise CantWorkOut("text used as yes/no")
    return _num(v) != 0


def _is_number(v: Any) -> bool:
    return isinstance(v, Decimal | date) and not isinstance(v, bool)


def _same(a: Any, b: Any) -> bool:
    """Spreadsheet equality: text ignores case, a blank equals 0 and empty text."""
    if a is None or a == "":
        return b is None or b == "" or (_is_number(b) and _num(b) == 0) or b is False
    if b is None or b == "":
        return _same(b, a)
    if _is_number(a) and _is_number(b):
        return _num(a) == _num(b)
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold() == b.casefold()
    return False


def _order(a: Any, b: Any) -> int:
    """-1, 0 or 1. Numbers sort before text, text before yes/no (as spreadsheets do)."""

    def rank(v: Any) -> int:
        if v is None or _is_number(v):
            return 0
        return 1 if isinstance(v, str) else 2

    if rank(a) != rank(b):
        if a is None or b is None:  # a blank compares as 0 or empty text
            a = "" if isinstance(b, str) else a
            b = "" if isinstance(a, str) else b
        else:
            return -1 if rank(a) < rank(b) else 1
    if isinstance(a, str) or isinstance(b, str):
        x, y = _str(a).casefold(), _str(b).casefold()
    else:
        x, y = _num(a), _num(b)
    return (x > y) - (x < y)


_CRITERION = re.compile(r"^(<>|>=|<=|=|<|>)?(.*)$", re.DOTALL)


def _criterion(crit: Any) -> Callable[[Any], bool]:
    """A SUMIF/COUNTIF condition: ``"<>Cancelled"``, ``">=5"``, a value, ``"Lag*"``."""
    if not isinstance(crit, str):
        return lambda v: _same(v, crit)
    m = _CRITERION.match(crit)
    op, rest = (m.group(1) or "="), m.group(2) if m else crit
    target = typed(rest)
    if op == "=" and isinstance(target, str) and ("*" in target or "?" in target):
        pattern = re.compile(
            "^" + re.escape(target).replace(r"\*", ".*").replace(r"\?", ".") + "$",
            re.IGNORECASE | re.DOTALL,
        )
        return lambda v: bool(pattern.match(_str(v)))
    if op == "=":
        return lambda v: _same(v, target) if target is not None else (v is None or v == "")
    if op == "<>":
        return lambda v: not _same(v, target) if target is not None else not (v is None or v == "")

    def compare(v: Any) -> bool:
        if v is None or (_is_number(target) and not _is_number(v)):
            return False
        o = _order(v, target)
        return {"<": o < 0, ">": o > 0, "<=": o <= 0, ">=": o >= 0}[op]

    return compare


def _round(x: Decimal, places: Decimal, mode: str) -> Decimal:
    q = Decimal(1).scaleb(-int(places))
    if mode == ROUND_HALF_UP:
        return x.quantize(q, rounding=ROUND_HALF_UP) if x >= 0 else -(-x).quantize(q, ROUND_HALF_UP)
    if mode == "up":  # away from zero
        r = ROUND_CEILING if x >= 0 else ROUND_FLOOR
    else:  # toward zero
        r = ROUND_FLOOR if x >= 0 else ROUND_CEILING
    return x.quantize(q, rounding=r)


# --- Working a formula out ----------------------------------------------------------------------


class _Eval:
    def __init__(self, book: _Book, sheet: str, row: int):
        self.book = book
        self.here = book.sheet(sheet)
        self.row = row

    def scalar(self, node: Any) -> Any:
        value = self.value(node)
        if isinstance(value, _Range):
            line = value.line()
            if len(line) == 1:
                return line[0]
            raise CantWorkOut("a range where one value is needed")
        return value

    def value(self, node: Any) -> Any:
        kind = node[0]
        if kind == "num":
            return Decimal(node[1])
        if kind == "str":
            return node[1]
        if kind == "bool":
            return node[1]
        if kind == "empty":
            return None
        if kind == "neg":
            return -_num(self.scalar(node[1]))
        if kind == "ref":
            return self.ref(node[1])
        if kind == "bin":
            return self.binary(node[1], self.scalar(node[2]), self.scalar(node[3]))
        if kind == "cmp":
            a, b = self.scalar(node[2]), self.scalar(node[3])
            op = node[1]
            if op == "=":
                return _same(a, b)
            if op == "<>":
                return not _same(a, b)
            o = _order(a, b)
            return {"<": o < 0, ">": o > 0, "<=": o <= 0, ">=": o >= 0}[op]
        if kind == "func":
            fn = _FUNCS.get(node[1])
            if fn is None:
                raise CantWorkOut(f"{node[1]} is not worked out")
            return fn(self, node[2])
        raise CantWorkOut("unknown part")

    def ref(self, ref: Ref) -> Any:
        sheet = self.book.sheet(ref.sheet) if ref.sheet else self.here
        if not ref.is_range and ref.row is not None:
            return self.book.cell(sheet, ref.col, ref.row)
        cols = _letters_between(ref.col, ref.col2 or ref.col)
        grid = [
            [self.book.cell(sheet, col, n) for col in cols] for n in self.book.numbers(sheet, ref)
        ]
        return _Range(grid)

    def binary(self, op: str, a: Any, b: Any) -> Any:
        if op == "&":
            return _str(a) + _str(b)
        if op in ("+", "-"):
            # A date plus or minus days is a date; one date minus another is days.
            if isinstance(a, date) and not isinstance(b, date):
                days = _num(b)
                step = timedelta(days=float(days))
                return a + step if op == "+" else a - step
            if op == "+" and isinstance(b, date) and not isinstance(a, date):
                return b + timedelta(days=float(_num(a)))
            x, y = _num(a), _num(b)
            return x + y if op == "+" else x - y
        x, y = _num(a), _num(b)
        if op == "*":
            return x * y
        if op == "/":
            if y == 0:
                raise CantWorkOut("division by zero")
            return x / y
        if op == "^":
            return Decimal(str(math.pow(float(x), float(y))))
        raise CantWorkOut(op)

    # helpers for functions
    def args(self, args: list[Any]) -> list[Any]:
        return [self.value(a) for a in args]

    def flat(self, args: list[Any]) -> list[Any]:
        out: list[Any] = []
        for v in self.args(args):
            out.extend(v.flat() if isinstance(v, _Range) else [v])
        return out

    def line(self, node: Any) -> list[Any]:
        v = self.value(node)
        return v.line() if isinstance(v, _Range) else [v]


def _if(ev: _Eval, a: list[Any]) -> Any:
    if _bool(ev.scalar(a[0])):
        return ev.value(a[1]) if len(a) > 1 else True
    return ev.value(a[2]) if len(a) > 2 else False


def _iferror(ev: _Eval, a: list[Any]) -> Any:
    try:
        return ev.value(a[0])
    except Pending:
        raise
    except (CantWorkOut, ArithmeticError, ValueError, TypeError, IndexError):
        return ev.value(a[1]) if len(a) > 1 else None


def _numbers(values: list[Any]) -> list[Decimal]:
    return [_num(v) for v in values if _is_number(v)]


def _match_index(ev: _Eval, key: Any, within: list[Any], mode: Any = None) -> int:
    mode_n = _num(mode) if mode is not None else Decimal(1)
    if mode_n == 0 or isinstance(key, str):
        crit = _criterion(key) if isinstance(key, str) and ("*" in key or "?" in key) else None
        for i, v in enumerate(within):
            if (crit(v) if crit else _same(v, key)) and not (v is None and key is not None):
                return i
        raise CantWorkOut("no match")
    # sorted lookups: the last value not past the key
    best = -1
    for i, v in enumerate(within):
        if v is None:
            continue
        o = _order(v, key)
        if (mode_n > 0 and o <= 0) or (mode_n < 0 and o >= 0):
            best = i
    if best < 0:
        raise CantWorkOut("no match")
    return best


def _index(ev: _Eval, a: list[Any]) -> Any:
    v = ev.value(a[0])
    grid = v.grid if isinstance(v, _Range) else [[v]]
    r = int(_num(ev.scalar(a[1]))) if len(a) > 1 and a[1][0] != "empty" else 1
    c = int(_num(ev.scalar(a[2]))) if len(a) > 2 else 1
    if len(grid) == 1 and len(a) == 2:  # one row: the number picks a column
        r, c = 1, r
    if r < 1 or c < 1 or r > len(grid) or c > len(grid[r - 1]):
        raise CantWorkOut("outside the range")
    return grid[r - 1][c - 1]


def _match(ev: _Eval, a: list[Any]) -> Any:
    mode = ev.scalar(a[2]) if len(a) > 2 else None
    return Decimal(_match_index(ev, ev.scalar(a[0]), ev.line(a[1]), mode) + 1)


def _vlookup(ev: _Eval, a: list[Any]) -> Any:
    key = ev.scalar(a[0])
    table = ev.value(a[1])
    grid = table.grid if isinstance(table, _Range) else [[table]]
    col = int(_num(ev.scalar(a[2])))
    approx = len(a) < 4 or _bool(ev.scalar(a[3]))
    i = _match_index(ev, key, [row[0] for row in grid], 1 if approx else 0)
    return grid[i][col - 1]


def _xlookup(ev: _Eval, a: list[Any]) -> Any:
    key = ev.scalar(a[0])
    within = ev.line(a[1])
    found = ev.line(a[2])
    search = int(_num(ev.scalar(a[5]))) if len(a) > 5 and a[5][0] != "empty" else 1
    order = range(len(within) - 1, -1, -1) if search < 0 else range(len(within))
    for i in order:
        if _same(within[i], key) and within[i] is not None:
            return found[i]
    if len(a) > 3 and a[3][0] != "empty":
        return ev.value(a[3])
    raise CantWorkOut("no match")


def _ifs_rows(ev: _Eval, pairs: list[Any]) -> list[bool]:
    """Which rows meet every (range, condition) pair."""
    keep: list[bool] | None = None
    for k in range(0, len(pairs) - 1, 2):
        cells = ev.line(pairs[k])
        test = _criterion(ev.scalar(pairs[k + 1]))
        hits = [test(v) for v in cells]
        keep = hits if keep is None else [x and y for x, y in zip(keep, hits, strict=False)]
    return keep or []


def _agg_if(name: str) -> Callable[[_Eval, list[Any]], Any]:
    def run(ev: _Eval, a: list[Any]) -> Any:
        if name.endswith("IFS") and name not in ("COUNTIFS",):
            values, keep = ev.line(a[0]), _ifs_rows(ev, a[1:])
        elif name == "COUNTIFS":
            keep = _ifs_rows(ev, a)
            values = keep
        else:  # SUMIF(range, crit, [sum_range]) / COUNTIF / AVERAGEIF
            keep = _ifs_rows(ev, a[:2])
            values = ev.line(a[2]) if len(a) > 2 else ev.line(a[0])
        picked = [v for v, k in zip(values, keep, strict=False) if k]
        if name.startswith("COUNT"):
            return Decimal(len(picked))
        nums = _numbers(picked)
        if name.startswith("SUM"):
            return sum(nums, Decimal(0))
        if name.startswith("AVERAGE"):
            if not nums:
                raise CantWorkOut("average of nothing")
            return sum(nums, Decimal(0)) / len(nums)
        if not nums:
            return Decimal(0)
        return max(nums) if name.startswith("MAX") else min(nums)

    return run


def _text_arg(ev: _Eval, a: list[Any], i: int, default: Any = None) -> Any:
    return ev.scalar(a[i]) if len(a) > i and a[i][0] != "empty" else default


def _left(ev: _Eval, a: list[Any]) -> str:
    n = int(_num(_text_arg(ev, a, 1, Decimal(1))))
    return _str(ev.scalar(a[0]))[:n]


def _right(ev: _Eval, a: list[Any]) -> str:
    n = int(_num(_text_arg(ev, a, 1, Decimal(1))))
    s = _str(ev.scalar(a[0]))
    return s[-n:] if n > 0 else ""


def _mid(ev: _Eval, a: list[Any]) -> str:
    s = _str(ev.scalar(a[0]))
    start = int(_num(ev.scalar(a[1])))
    n = int(_num(ev.scalar(a[2])))
    return s[start - 1 : start - 1 + n]


def _date(ev: _Eval, a: list[Any]) -> date:
    y, m, d = (int(_num(ev.scalar(x))) for x in a[:3])
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return date(y, m, 1) + timedelta(days=d - 1)


def _as_date(v: Any) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return _EPOCH + timedelta(days=int(_num(v)))


def _round_fn(mode: str) -> Callable[[_Eval, list[Any]], Any]:
    def run(ev: _Eval, a: list[Any]) -> Any:
        places = _num(_text_arg(ev, a, 1, Decimal(0)))
        return _round(_num(ev.scalar(a[0])), places, mode)

    return run


def _avg(values: list[Decimal]) -> Decimal:
    if not values:
        raise CantWorkOut("average of nothing")
    return sum(values, Decimal(0)) / len(values)


_FUNCS: dict[str, Callable[[_Eval, list[Any]], Any]] = {
    "IF": _if,
    "IFERROR": _iferror,
    "IFNA": _iferror,
    "AND": lambda ev, a: all(_bool(v) for v in ev.flat(a) if v is not None),
    "OR": lambda ev, a: any(_bool(v) for v in ev.flat(a) if v is not None),
    "NOT": lambda ev, a: not _bool(ev.scalar(a[0])),
    "ISBLANK": lambda ev, a: ev.scalar(a[0]) in (None, ""),
    "ISNUMBER": lambda ev, a: _is_number(ev.scalar(a[0])),
    "ROUND": _round_fn(ROUND_HALF_UP),
    "ROUNDUP": _round_fn("up"),
    "ROUNDDOWN": _round_fn("down"),
    "INT": lambda ev, a: _num(ev.scalar(a[0])).to_integral_value(rounding=ROUND_FLOOR),
    "ABS": lambda ev, a: abs(_num(ev.scalar(a[0]))),
    "MIN": lambda ev, a: min(_numbers(ev.flat(a)), default=Decimal(0)),
    "MAX": lambda ev, a: max(_numbers(ev.flat(a)), default=Decimal(0)),
    "SUM": lambda ev, a: sum(_numbers(ev.flat(a)), Decimal(0)),
    "AVERAGE": lambda ev, a: _avg(_numbers(ev.flat(a))),
    "COUNT": lambda ev, a: Decimal(len(_numbers(ev.flat(a)))),
    "COUNTA": lambda ev, a: Decimal(sum(1 for v in ev.flat(a) if v not in (None, ""))),
    "SUMIF": _agg_if("SUMIF"),
    "SUMIFS": _agg_if("SUMIFS"),
    "COUNTIF": _agg_if("COUNTIF"),
    "COUNTIFS": _agg_if("COUNTIFS"),
    "AVERAGEIF": _agg_if("AVERAGEIF"),
    "AVERAGEIFS": _agg_if("AVERAGEIFS"),
    "MAXIFS": _agg_if("MAXIFS"),
    "MINIFS": _agg_if("MINIFS"),
    "INDEX": _index,
    "MATCH": _match,
    "VLOOKUP": _vlookup,
    "XLOOKUP": _xlookup,
    "LEFT": _left,
    "RIGHT": _right,
    "MID": _mid,
    "LEN": lambda ev, a: Decimal(len(_str(ev.scalar(a[0])))),
    "TRIM": lambda ev, a: " ".join(_str(ev.scalar(a[0])).split()),
    "UPPER": lambda ev, a: _str(ev.scalar(a[0])).upper(),
    "LOWER": lambda ev, a: _str(ev.scalar(a[0])).lower(),
    "PROPER": lambda ev, a: _str(ev.scalar(a[0])).title(),
    "CONCAT": lambda ev, a: "".join(_str(v) for v in ev.flat(a)),
    "CONCATENATE": lambda ev, a: "".join(_str(v) for v in ev.flat(a)),
    "DATE": _date,
    "YEAR": lambda ev, a: Decimal(_as_date(ev.scalar(a[0])).year),
    "MONTH": lambda ev, a: Decimal(_as_date(ev.scalar(a[0])).month),
    "DAY": lambda ev, a: Decimal(_as_date(ev.scalar(a[0])).day),
    "TODAY": lambda ev, a: date.today(),
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return (
            value.date().isoformat() if value.time() == datetime.min.time() else value.isoformat()
        )
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        try:
            rounded = value.quantize(PLACES) if value.as_tuple().exponent < -10 else value
        except InvalidOperation:
            rounded = value
        text = format(rounded.normalize(), "f")
        return "0" if text in ("-0", "") else text
    return str(value)
