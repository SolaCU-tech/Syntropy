"""Values as they go into an exported file: what an owner reads, never IDs or JSON.

The same rules serve CSV and PDF: choices show their label, links the linked record's name,
yes/no fields "Yes"/"No", date-times the workspace's local time, and percent fields "12.5%".
CSV cells keep plain numbers (no currency sign or thousands separator) so a spreadsheet can
add them up; PDF cells use ``money_text`` instead.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from apps.insights.text import money_text
from apps.schema_registry.ssd.models import FieldDef, LogicalType

# A spreadsheet runs a cell that starts with one of these as a formula (CSV injection).
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe_text(value: str) -> str:
    """Text a spreadsheet won't run: a leading formula character gets an apostrophe."""
    return "'" + value if value.startswith(_FORMULA_START) else value


def local_time(value: str, tz: str) -> str:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if moment.tzinfo is None:
        return moment.strftime("%Y-%m-%d %H:%M")
    return moment.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M")


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def percent_text(value: Any) -> str:
    number = _decimal(value)
    if number is None:
        return str(value)
    shown = (number * 100).normalize()
    text = format(shown, "f")
    return f"{text}%"


def period_text(value: str, bucket: str | None) -> str:
    """A period's first day as people name the period: 2025-06, 2025 Q2, 2025."""
    try:
        first = datetime.fromisoformat(value).date()
    except ValueError:
        return value
    if bucket == "month":
        return first.strftime("%Y-%m")
    if bucket == "quarter":
        return f"{first.year} Q{(first.month - 1) // 3 + 1}"
    if bucket == "year":
        return str(first.year)
    if bucket == "week":
        return f"Week of {first.isoformat()}"
    return first.isoformat()


def field_cell(
    field: FieldDef,
    value: Any,
    *,
    tz: str,
    titles: dict[str, str] | None = None,
    pretty: bool = False,
) -> str:
    """One record value as text. ``titles`` maps linked record IDs to their names."""
    if value is None or value == "":
        return ""
    t = field.type
    if t == LogicalType.REFERENCE:
        name = (titles or {}).get(str(value))
        return safe_text(name) if name else ""
    if t == LogicalType.ENUM:
        label = next((o.label for o in field.options or [] if o.key == value), str(value))
        return safe_text(label)
    if t == LogicalType.BOOLEAN:
        return "Yes" if value else "No"
    if t == LogicalType.DATETIME:
        return local_time(str(value), tz)
    if t == LogicalType.DECIMAL and field.display_format == "percent":
        return percent_text(value)
    if t == LogicalType.DECIMAL and field.currency and pretty:
        number = _decimal(value)
        return money_text(number, field.currency) if number is not None else str(value)
    if t in (LogicalType.INTEGER, LogicalType.DECIMAL):
        return f"{value:,}" if pretty and isinstance(value, int) else str(value)
    return safe_text(str(value))


def result_cell(
    column: dict[str, Any],
    value: Any,
    *,
    tz: str,
    field: FieldDef | None = None,
    pretty: bool = False,
) -> str:
    """One cell of a query result (a report's rows), from the result's column description.

    ``field`` is the column's field when it shows one as it is (not a count or total), so a
    choice shows its label and a percent field its percent."""
    if value is None or value == "":
        return ""
    kind = column.get("type")
    if kind == "reference":
        name = value.get("title") if isinstance(value, dict) else None
        return safe_text(str(name)) if name else ""
    if kind == "period":
        return period_text(str(value), column.get("bucket"))
    if field is not None and column.get("role") != "measure" and not column.get("agg"):
        return field_cell(field, value, tz=tz, pretty=pretty)
    if kind == "boolean":
        return "Yes" if value else "No"
    if kind == "percent":  # a worked-out measure shown as a percent (a fraction stored)
        return percent_text(value) if pretty else str(value)
    if kind == "datetime":
        return local_time(str(value), tz)
    if kind == "money" and pretty:
        number = _decimal(value)
        return money_text(number, column.get("currency")) if number is not None else str(value)
    if kind in ("count", "integer") and pretty and isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, str):
        return safe_text(value)
    return str(value)
