"""Numbers as owners read them, made on the server so every card shows the same text."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

SYMBOLS = {"NGN": "₦", "USD": "$", "GBP": "£", "EUR": "€", "GHS": "GH₵", "ZAR": "R"}
CENT = Decimal("0.01")


def money_text(value: Decimal, currency: str | None) -> str:
    q = value.quantize(CENT)
    sign = "-" if q < 0 else ""
    q = abs(q)
    digits = f"{q:,.0f}" if q == q.to_integral_value() else f"{q:,.2f}"
    code = currency or "NGN"
    symbol = SYMBOLS.get(code)
    return f"{sign}{symbol}{digits}" if symbol else f"{sign}{code} {digits}"


def money(value: Decimal, currency: str | None) -> dict[str, Any]:
    return {
        "value": str(value.quantize(CENT)),
        "type": "money",
        "currency": currency,
        "text": money_text(value, currency),
    }


def count(value: int) -> dict[str, Any]:
    return {"value": value, "type": "count", "currency": None, "text": f"{value:,}"}


def percent(value: Decimal) -> dict[str, Any]:
    """A percentage shown whole and unsigned: the sentence says up or down."""
    whole = abs(value).quantize(Decimal(1))
    return {"value": str(whole), "type": "percent", "currency": None, "text": f"{whole}%"}


def quantity(value: Decimal) -> dict[str, Any]:
    whole = value == value.to_integral_value()
    shown = f"{value:,.0f}" if whole else f"{value.normalize():,}"
    return {"value": str(value), "type": "quantity", "currency": None, "text": shown}


def days(value: int) -> dict[str, Any]:
    return {"value": value, "type": "days", "currency": None, "text": f"{value:,}"}


def plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def decimal(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal(0)
    return Decimal(str(value))
