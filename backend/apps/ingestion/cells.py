"""Read single spreadsheet cells the way a Nigerian shop owner writes them (spec section 7).

Everything here is deterministic and pure. Each parser returns a ``Parsed`` result that says
whether the value is certain, needs the owner's confirmation (a suggestion), or can't be
read at all. Nothing guesses silently: "1.2k" is read as 1200 but flagged, because anything
that changes an amount's meaning is a "must decide" item (ADR-17).
"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

# Formula-like cells (CSV/formula injection). Stored as text, never evaluated.
FORMULA_PREFIXES = ("=", "+", "-", "@")


class Certainty(StrEnum):
    CERTAIN = "certain"
    SUGGESTED = "suggested"  # readable, but the owner must confirm the reading
    UNREADABLE = "unreadable"
    EMPTY = "empty"


@dataclass(frozen=True)
class Parsed:
    certainty: Certainty
    value: Any = None  # canonical form: str for decimals and dates, int, bool, str
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.certainty == Certainty.CERTAIN


EMPTY = Parsed(Certainty.EMPTY)


def unreadable(note: str) -> Parsed:
    return Parsed(Certainty.UNREADABLE, None, note)


def clean_text(raw: str | None) -> str:
    """Trim and collapse inner whitespace. Cells are untrusted text, never code."""
    if raw is None:
        return ""
    return " ".join(str(raw).split())


def is_blank(raw: str | None) -> bool:
    return clean_text(raw) in ("", "-", "--", "n/a", "N/A", "nil", "Nil", "NIL")


def looks_like_formula(raw: str) -> bool:
    text = raw.strip()
    if not text or text[0] not in FORMULA_PREFIXES:
        return False
    # A plain negative or signed number is not a formula.
    return not re.fullmatch(r"[+-]?\s*[\d,]+(\.\d+)?", text)


def normalize_key(raw: str) -> str:
    """How two cells are compared for "the same thing": case, spaces and dots ignored."""
    return re.sub(r"[\s.]+", " ", clean_text(raw).casefold()).strip()


# --- Numbers and money ---------------------------------------------------------------------

_CURRENCY = r"(?:₦|ngn|n(?=\s?\d)|naira|#)"
_PLAIN_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
_GROUPED_NUMBER = re.compile(r"^-?\d{1,3}(,\d{3})+(\.\d+)?$")
_SUFFIX_NUMBER = re.compile(r"^(-?\d+(?:\.\d+)?)\s*(k|m)$", re.IGNORECASE)
_PERCENT_NUMBER = re.compile(r"^-?\d+(\.\d+)?%$")
_SUFFIXES = {"k": Decimal(1000), "m": Decimal(1_000_000)}


def _strip_currency(text: str) -> str:
    text = text.strip()
    text = re.sub(rf"^{_CURRENCY}\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*(naira|ngn)$", "", text, flags=re.IGNORECASE)
    # Accounting negatives: (1,200)
    if re.fullmatch(r"\(.*\)", text):
        text = "-" + text[1:-1].strip()
    return text.replace(" ", "")


def _decimal_text(d: Decimal, scale: int | None) -> str:
    if scale is not None:
        d = d.quantize(Decimal(1).scaleb(-scale)) if scale > 0 else d.quantize(Decimal(1))
    text = format(d, "f")
    return text


def parse_number(raw: str | None, *, scale: int | None = None, money: bool = False) -> Parsed:
    """Read a number or an amount. Decimals come back as strings (ADR-25)."""
    if is_blank(raw):
        return EMPTY
    text = clean_text(raw)
    stripped = _strip_currency(text) if money else text.replace(" ", "")
    if _PLAIN_NUMBER.fullmatch(stripped) or _GROUPED_NUMBER.fullmatch(stripped):
        try:
            d = Decimal(stripped.replace(",", ""))
        except InvalidOperation:
            return unreadable("Not a number")
        return _fit_scale(d, scale)
    if not money and _PERCENT_NUMBER.fullmatch(stripped):
        # "10%" is the fraction 0.1, as a spreadsheet keeps it (shown as a percent).
        return _fit_scale(Decimal(stripped[:-1].replace(",", "")) / 100, scale)
    suffix = _SUFFIX_NUMBER.fullmatch(stripped)
    if suffix:
        d = Decimal(suffix.group(1)) * _SUFFIXES[suffix.group(2).lower()]
        result = _fit_scale(d, scale)
        if result.certainty == Certainty.CERTAIN:
            return Parsed(
                Certainty.SUGGESTED,
                result.value,
                f"Read '{text}' as {result.value}",
            )
        return result
    return unreadable(f"Couldn't read '{text}' as {'an amount' if money else 'a number'}")


# Typed numbers have a few digits; a formula's result read from Excel (a binary double)
# carries 15 to 17 significant digits.
FLOAT_NOISE_DIGITS = 15


def _fit_scale(d: Decimal, scale: int | None) -> Parsed:
    if scale is not None:
        exponent = d.as_tuple().exponent
        places = -exponent if isinstance(exponent, int) and exponent < 0 else 0
        if places > scale and len(d.as_tuple().digits) >= FLOAT_NOISE_DIGITS:
            # A spreadsheet formula's result (203519.99999999997, 0.013333333333333334):
            # binary floating-point noise nobody typed, so rounding it is what Excel shows.
            return Parsed(Certainty.CERTAIN, _decimal_text(d, scale))
        if places > scale:
            # Never round silently what someone typed (12.345 as money): wrong totals cost
            # owners real money.
            return Parsed(
                Certainty.SUGGESTED,
                _decimal_text(d, scale),
                f"Has more than {scale} decimal places",
            )
    return Parsed(Certainty.CERTAIN, _decimal_text(d, scale))


def parse_integer(raw: str | None) -> Parsed:
    result = parse_number(raw)
    if result.certainty in (Certainty.EMPTY, Certainty.UNREADABLE):
        return result
    d = Decimal(result.value)
    if d != d.to_integral_value():
        return unreadable(f"'{clean_text(raw)}' is not a whole number")
    if abs(d) > 2**53 - 1:
        return unreadable("Number is too large")
    return Parsed(result.certainty, int(d), result.note)


# --- Booleans ------------------------------------------------------------------------------

_TRUE = {"yes", "y", "true", "t", "1", "paid", "done", "x", "✓"}
_FALSE = {"no", "n", "false", "f", "0", "not paid", "unpaid", "pending"}


def parse_boolean(raw: str | None) -> Parsed:
    if is_blank(raw):
        return EMPTY
    text = normalize_key(raw or "")
    if text in _TRUE:
        return Parsed(Certainty.CERTAIN, True)
    if text in _FALSE:
        return Parsed(Certainty.CERTAIN, False)
    return unreadable(f"Couldn't read '{clean_text(raw)}' as yes or no")


# --- Dates ---------------------------------------------------------------------------------


class DateOrder(StrEnum):
    DAY_FIRST = "day_first"
    MONTH_FIRST = "month_first"


_ISO_DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")
_NUMERIC_DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})$")
_MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ]
    )
    for m in names
}
_NAMED_DATE = re.compile(
    r"^(?:(\d{1,2})(?:st|nd|rd|th)?[\s\-/]+([a-z]+)\.?|([a-z]+)\.?[\s\-/]+(\d{1,2})(?:st|nd|rd|th)?,?)"
    r"[\s\-/,]+(\d{2}|\d{4})$",
    re.IGNORECASE,
)


def _year(text: str) -> int:
    y = int(text)
    return y + 2000 if y < 100 else y


def _make_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def date_readings(raw: str | None) -> tuple[date | None, date | None, bool]:
    """The day-first and month-first readings of a date cell, and whether its order is fixed.

    ISO and named-month dates have one reading regardless of convention (``fixed`` is True).
    """
    text = clean_text(raw)
    iso = _ISO_DATE.fullmatch(text)
    if iso:
        d = _make_date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        return d, d, True
    named = _NAMED_DATE.fullmatch(text)
    if named:
        day, month_name = named.group(1), named.group(2)
        if day is None:
            month_name, day = named.group(3), named.group(4)
        month = _MONTHS.get(month_name.lower())
        d = _make_date(_year(named.group(5)), month, int(day)) if month else None
        return d, d, True
    numeric = _NUMERIC_DATE.fullmatch(text)
    if numeric:
        a, b, y = int(numeric.group(1)), int(numeric.group(2)), _year(numeric.group(3))
        return _make_date(y, b, a), _make_date(y, a, b), False
    return None, None, False


def parse_date(raw: str | None, order: DateOrder = DateOrder.DAY_FIRST) -> Parsed:
    """Read a date in the column's convention; the column decides the order, not the cell."""
    if is_blank(raw):
        return EMPTY
    day_first, month_first, _fixed = date_readings(raw)
    chosen = day_first if order == DateOrder.DAY_FIRST else month_first
    if chosen is None:
        other = month_first if order == DateOrder.DAY_FIRST else day_first
        if other is not None:
            return unreadable(f"'{clean_text(raw)}' doesn't fit this column's date order")
        return unreadable(f"Couldn't read '{clean_text(raw)}' as a date")
    return Parsed(Certainty.CERTAIN, chosen.isoformat())


def parse_datetime(raw: str | None) -> Parsed:
    if is_blank(raw):
        return EMPTY
    text = clean_text(raw)
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        day = parse_date(text)
        if day.ok:
            return Parsed(Certainty.CERTAIN, f"{day.value}T00:00:00Z")
        return unreadable(f"Couldn't read '{text}' as a date and time")
    if value.tzinfo is None:
        return Parsed(Certainty.CERTAIN, value.isoformat() + "Z")
    return Parsed(Certainty.CERTAIN, value.isoformat().replace("+00:00", "Z"))


@dataclass(frozen=True)
class DateConvention:
    """What a whole column says about its date order (spec section 7, ambiguous dates)."""

    order: DateOrder | None  # None when the column doesn't settle it
    ambiguous: bool  # every numeric date reads validly both ways
    conflicting: bool  # some dates only work day-first, others only month-first
    examples: tuple[str, ...] = ()


def detect_date_convention(values: list[str]) -> DateConvention:
    day_only = month_only = both = 0
    examples: list[str] = []
    for raw in values:
        if is_blank(raw):
            continue
        day_first, month_first, fixed = date_readings(raw)
        if fixed:
            continue
        if day_first and month_first:
            if day_first != month_first:
                both += 1
                if len(examples) < 3:
                    examples.append(clean_text(raw))
        elif day_first:
            day_only += 1
        elif month_first:
            month_only += 1
    if day_only and month_only:
        return DateConvention(None, False, True, tuple(examples))
    if day_only:
        return DateConvention(DateOrder.DAY_FIRST, False, False)
    if month_only:
        return DateConvention(DateOrder.MONTH_FIRST, False, False)
    if both:
        return DateConvention(None, True, False, tuple(examples))
    return DateConvention(DateOrder.DAY_FIRST, False, False)


def looks_like_date(raw: str) -> bool:
    d1, d2, _ = date_readings(raw)
    return d1 is not None or d2 is not None
