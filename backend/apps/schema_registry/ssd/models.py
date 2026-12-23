"""Syntropy Schema Definition (SSD) v1 as Pydantic models.

The SSD is the canonical, versioned JSON description of a workspace's structure: logical
tables, fields, relationships and source mappings (spec section 8). It never contains SQL and
is independent of how records are stored (ADR-07).

Every rule the backend relies on is checked here, so an SSD that parses is safe to publish.
Rule violations raise errors with stable ``ssd_*`` codes, which tests and (later) the AI QA
pass can match on.
"""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    StringConstraints,
    model_validator,
)
from pydantic_core import PydanticCustomError

from . import rules as rule_lang
from .naming import MACHINE_KEY_PATTERN, MAX_KEY_LENGTH, RESERVED_KEYS

SPEC_VERSION = "1.0"

# Limits keep a single schema reviewable and every query plan bounded.
MAX_TABLES = 100
MAX_FIELDS_PER_TABLE = 200
MAX_RELATIONSHIPS = 500
MAX_ENUM_OPTIONS = 100
MAX_SOURCE_MAPPINGS = 5000
MAX_DECIMAL_PRECISION = 28
MAX_DECIMAL_SCALE = 10

# Immutable IDs. The registry generates them as prefix + hex; hand-written examples may use
# readable ones such as ``tbl_customers``.
TableId = Annotated[str, StringConstraints(pattern=r"^tbl_[a-z0-9_]{3,48}$")]
FieldId = Annotated[str, StringConstraints(pattern=r"^fld_[a-z0-9_]{3,48}$")]
RelationshipId = Annotated[str, StringConstraints(pattern=r"^rel_[a-z0-9_]{3,48}$")]
MappingId = Annotated[str, StringConstraints(pattern=r"^map_[a-z0-9_]{3,48}$")]

MachineKey = Annotated[
    str, StringConstraints(pattern=MACHINE_KEY_PATTERN, max_length=MAX_KEY_LENGTH)
]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
IconName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=64)]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
# Decimals travel as strings, never floats (ADR-25).
DecimalString = Annotated[str, StringConstraints(pattern=r"^-?\d{1,28}(\.\d{1,10})?$")]


class LogicalType(StrEnum):
    TEXT = "text"
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    ENUM = "enum"
    REFERENCE = "reference"


class DisplayRole(StrEnum):
    """How the UI, reports and insights should treat a field."""

    TITLE = "title"  # the record's name in lists and link pickers; text, one per table
    MONEY = "money"  # a decimal with a currency
    QUANTITY = "quantity"  # an integer or decimal count of things
    STATUS = "status"  # an enum shown as a badge
    DATE = "date"  # the date that places a record in time (for period reports)


class Cardinality(StrEnum):
    MANY_TO_ONE = "many_to_one"  # many sales -> one customer
    ONE_TO_ONE = "one_to_one"  # requires the reference field to be unique


class DeletePolicy(StrEnum):
    RESTRICT = "restrict"  # the default: a referenced record can't be deleted
    CASCADE = "cascade"
    SET_NULL = "set_null"  # only for optional relationships


class Transform(StrEnum):
    """Deterministic transforms applied to a source value during import (Phase 4)."""

    NONE = "none"
    TRIM = "trim"
    PARSE_INTEGER = "parse_integer"
    PARSE_DECIMAL = "parse_decimal"
    PARSE_MONEY = "parse_money"
    PARSE_DATE_DAY_FIRST = "parse_date_day_first"
    PARSE_DATE_MONTH_FIRST = "parse_date_month_first"
    PARSE_DATETIME = "parse_datetime"
    PARSE_BOOLEAN = "parse_boolean"
    ENUM_LOOKUP = "enum_lookup"
    LINK_LOOKUP = "link_lookup"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _error(code: str, message: str, **ctx: object) -> PydanticCustomError:
    return PydanticCustomError(f"ssd_{code}", message, ctx or None)


def _reserved_key_check(key: str, where: str) -> None:
    if key in RESERVED_KEYS:
        raise _error("reserved_key", "{where} key '{key}' is a reserved word", where=where, key=key)


class EnumOption(_Model):
    key: MachineKey
    label: Label


class Provenance(_Model):
    """Where a field came from: who proposed it and from which source column."""

    origin: Literal["manual", "ai", "import"] = "manual"
    source_file: Description | None = None
    source_column: Description | None = None
    note: Description | None = None


MAX_BALANCE_MOVEMENTS = 10


class Movement(_Model):
    """Records in another table that move a balance: each links here through ``via`` (a
    reference field on that table) and moves it by ``amount`` (a number on that table)."""

    via: FieldId
    amount: FieldId
    # When the movement links to a record in between (a delivery links to a product, and
    # the product to its inventory record): the reference field on that record (ADR-32).
    then: FieldId | None = None
    # Only movement records matching this condition count, such as leaving out cancelled
    # and returned sales (a condition in the ADR-32 rule language, on the movement record).
    where: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _check_where(self) -> "Movement":
        if self.where is not None:
            try:
                rule_lang.check_cond_shape(self.where)
            except rule_lang.RuleShapeError as exc:
                raise _error("invalid_balance", "Movement: {reason}", reason=str(exc)) from None
        return self


class Balance(_Model):
    """A worked-out number (ADR-29), such as stock on hand.

    Its value is ``start`` (a number on the same record, such as the last stock count) plus
    every ``add`` movement minus every ``subtract`` movement, counting only movement records
    created after ``start`` was last set. Nobody types it in.
    """

    start: FieldId
    add: Annotated[list[Movement], Field(max_length=MAX_BALANCE_MOVEMENTS)] = []
    subtract: Annotated[list[Movement], Field(max_length=MAX_BALANCE_MOVEMENTS)] = []


class Generated(_Model):
    """A record number the server gives each new record, such as TLR-001 (ADR-30).

    Numbers count up per field, are never reused (not even after a delete), and are given
    when a record is saved on the server (an offline record gets its number when it syncs).
    Nobody types them in."""

    prefix: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]{0,7}$")]
    width: Annotated[int, Field(ge=1, le=9)] = 3

    def format(self, number: int) -> str:
        return f"{self.prefix}-{number:0{self.width}d}"


class Rule(_Model):
    """How a worked-out field gets its value (ADR-32). The expression language is in
    ``rules.py``; the SSD checks every field and link a rule names.

    * ``fill``: worked out once, when the record is saved, from this record and the records
      it links to (a unit price from the product, a tier chosen by a condition). The value
      is then kept, so later price changes never move old records; people allowed to can
      change it.
    * ``formula``: worked out live from this record and the records it links to (a line
      total). Never typed in.
    * ``total``: worked out live across the records in another table that link here through
      ``via`` (a product's units sold, a customer's lifetime spend), optionally only those
      matching ``where``. Never typed in.
    """

    kind: Literal["fill", "formula", "total"]
    expr: dict[str, Any] | None = None
    via: FieldId | None = None
    # A total over records that reach this one through a record in between (an item links
    # to its receipt, and the receipt to the customer): the reference field on that record.
    then: FieldId | None = None
    agg: Literal["sum", "count", "avg", "min", "max", "latest"] | None = None
    of: dict[str, Any] | None = None
    # For ``latest``: the field of the linked records that says which is latest (a date);
    # without it, the record added last.
    order_by: FieldId | None = None
    where: dict[str, Any] | None = None
    # Where the rule came from: the file's own formula, the AI's reading of the data (and
    # checked against it), the AI's reasoning only, or a person.
    origin: Literal["formula", "data", "ai", "manual"] = "manual"

    @model_validator(mode="after")
    def _check_shape(self) -> "Rule":
        try:
            if self.kind == "total":
                if self.expr is not None or self.via is None or self.agg is None:
                    raise rule_lang.RuleShapeError("a total needs via and agg, and no expr")
                if (self.agg == "count") != (self.of is None):
                    raise rule_lang.RuleShapeError("a count takes no 'of'; other totals need one")
                if self.order_by is not None and self.agg != "latest":
                    raise rule_lang.RuleShapeError("only a latest value is ordered")
                if self.of is not None:
                    rule_lang.check_shape(self.of)
                if self.where is not None:
                    rule_lang.check_cond_shape(self.where)
            else:
                if self.expr is None or any(
                    v is not None
                    for v in (self.via, self.then, self.agg, self.of, self.where, self.order_by)
                ):
                    raise rule_lang.RuleShapeError(f"a {self.kind} rule needs only expr")
                rule_lang.check_shape(self.expr)
        except rule_lang.RuleShapeError as exc:
            raise _error("invalid_rule", "Rule: {reason}", reason=str(exc)) from None
        return self

    @property
    def live(self) -> bool:
        return self.kind in ("formula", "total")


class FieldDef(_Model):
    id: FieldId
    key: MachineKey
    label: Label
    description: Description | None = None
    type: LogicalType
    required: bool = False
    unique: bool = False
    default: StrictStr | StrictBool | StrictInt | None = None
    min_value: DecimalString | None = None
    max_value: DecimalString | None = None
    max_length: Annotated[int, Field(ge=1, le=10_000)] | None = None
    precision: Annotated[int, Field(ge=1, le=MAX_DECIMAL_PRECISION)] | None = None
    scale: Annotated[int, Field(ge=0, le=MAX_DECIMAL_SCALE)] | None = None
    currency: CurrencyCode | None = None
    options: Annotated[list[EnumOption], Field(max_length=MAX_ENUM_OPTIONS)] | None = None
    display_role: DisplayRole | None = None
    provenance: Provenance | None = None
    # Set for a worked-out field (ADR-29); the SSD checks the fields it names.
    balance: Balance | None = None
    # Set for a record number the server gives (ADR-30).
    generated: Generated | None = None
    # How a decimal is shown: "percent" shows a stored fraction (0.0133) as 1.33%.
    display_format: Literal["percent"] | None = None
    # Set for a worked-out field (ADR-32): filled in at save time, or worked out live.
    rule: Rule | None = None

    @property
    def computed(self) -> bool:
        """Worked out when read, never stored or typed in (ADR-29 balances, ADR-32 live rules)."""
        return self.balance is not None or (self.rule is not None and self.rule.live)

    @model_validator(mode="after")
    def _check_type_rules(self) -> "FieldDef":
        _reserved_key_check(self.key, "Field")
        t = self.type
        where = f"Field '{self.key}'"

        allowed_extras = {
            LogicalType.TEXT: {"max_length"},
            LogicalType.INTEGER: {"min_value", "max_value"},
            LogicalType.DECIMAL: {"min_value", "max_value", "precision", "scale", "currency"},
            LogicalType.ENUM: {"options"},
        }.get(t, set())
        for extra in ("max_length", "min_value", "max_value", "precision", "scale", "currency"):
            if getattr(self, extra) is not None and extra not in allowed_extras:
                raise _error(
                    "constraint_not_allowed",
                    "{where}: '{extra}' does not apply to type '{type}'",
                    where=where,
                    extra=extra,
                    type=t.value,
                )
        if self.options is not None and t != LogicalType.ENUM:
            raise _error(
                "constraint_not_allowed",
                "{where}: 'options' only apply to enum fields",
                where=where,
            )

        if t == LogicalType.ENUM:
            if not self.options:
                raise _error("enum_without_options", "{where}: enum needs options", where=where)
            keys = [o.key for o in self.options]
            if len(keys) != len(set(keys)):
                raise _error(
                    "duplicate_option", "{where}: enum option keys must be unique", where=where
                )

        if t == LogicalType.DECIMAL:
            if self.scale is None:
                raise _error("decimal_without_scale", "{where}: decimal needs a scale", where=where)
            if self.precision is not None and self.precision < self.scale:
                raise _error(
                    "invalid_precision",
                    "{where}: precision must be at least the scale",
                    where=where,
                )

        if t == LogicalType.INTEGER:
            for bound in (self.min_value, self.max_value):
                if bound is not None and "." in bound:
                    raise _error(
                        "invalid_range", "{where}: integer bounds must be whole", where=where
                    )

        if (
            self.min_value is not None
            and self.max_value is not None
            and Decimal(self.min_value) > Decimal(self.max_value)
        ):
            raise _error("invalid_range", "{where}: min_value is above max_value", where=where)

        if t == LogicalType.REFERENCE and self.default is not None:
            raise _error(
                "invalid_default", "{where}: a reference field can't have a default", where=where
            )
        if self.default is not None:
            self._check_default(where)

        self._check_display_role(where)
        if self.balance is not None:
            self._check_balance(where)
        if self.generated is not None:
            self._check_generated(where)
        if self.rule is not None:
            self._check_rule(where)
        if self.display_format is not None and t != LogicalType.DECIMAL:
            raise _error(
                "constraint_not_allowed",
                "{where}: a percent display only applies to decimal fields",
                where=where,
            )
        return self

    def _check_generated(self, where: str) -> None:
        if self.type != LogicalType.TEXT or not self.unique:
            raise _error(
                "invalid_generated", "{where}: a record number must be unique text", where=where
            )
        if self.required or self.default is not None or self.balance is not None:
            raise _error(
                "invalid_generated",
                "{where}: a record number can't be required, worked out or have a default",
                where=where,
            )

    def _check_rule(self, where: str) -> None:
        if self.balance is not None or self.generated is not None:
            raise _error(
                "invalid_rule",
                "{where}: a field has only one way of being worked out",
                where=where,
            )
        allowed = (LogicalType.INTEGER, LogicalType.DECIMAL, LogicalType.TEXT, LogicalType.ENUM)
        if self.rule.kind == "fill":  # type: ignore[union-attr]
            # A link copied from a linked record (a repayment's customer, from its invoice).
            allowed = (*allowed, LogicalType.REFERENCE)
        if self.rule.kind == "total" and self.rule.agg != "latest":  # type: ignore[union-attr]
            allowed = (LogicalType.INTEGER, LogicalType.DECIMAL)
        if self.type not in allowed:
            raise _error(
                "invalid_rule",
                "{where}: a rule can't work out a {type} field",
                where=where,
                type=self.type.value,
            )
        if self.rule.live and (self.required or self.unique or self.default is not None):  # type: ignore[union-attr]
            raise _error(
                "invalid_rule",
                "{where}: a live worked-out field can't be required, unique or have a default",
                where=where,
            )

    def _check_balance(self, where: str) -> None:
        if self.type not in (LogicalType.INTEGER, LogicalType.DECIMAL):
            raise _error(
                "invalid_balance", "{where}: a worked-out field must be a number", where=where
            )
        if self.required or self.unique or self.default is not None:
            raise _error(
                "invalid_balance",
                "{where}: a worked-out field can't be required, unique or have a default",
                where=where,
            )
        if not self.balance.add and not self.balance.subtract:  # type: ignore[union-attr]
            raise _error(
                "invalid_balance", "{where}: a worked-out field needs a movement", where=where
            )

    def _check_default(self, where: str) -> None:
        value, t = self.default, self.type
        ok = False
        if t == LogicalType.TEXT:
            ok = isinstance(value, str) and (
                self.max_length is None or len(value) <= self.max_length
            )
        elif t == LogicalType.INTEGER:
            ok = isinstance(value, int) and not isinstance(value, bool)
            ok = ok and self._within_range(Decimal(value))
        elif t == LogicalType.DECIMAL:
            ok = isinstance(value, str) and self._decimal_fits(value)
        elif t == LogicalType.BOOLEAN:
            ok = isinstance(value, bool)
        elif t == LogicalType.DATE:
            ok = isinstance(value, str) and _parses(date.fromisoformat, value)
        elif t == LogicalType.DATETIME:
            ok = isinstance(value, str) and _parses(datetime.fromisoformat, value)
        elif t == LogicalType.ENUM:
            ok = isinstance(value, str) and value in {o.key for o in self.options or []}
        if not ok:
            raise _error(
                "invalid_default",
                "{where}: default {value!r} is not a valid {type}",
                where=where,
                value=value,
                type=t.value,
            )

    def _decimal_fits(self, value: str) -> bool:
        if not re.fullmatch(r"-?\d+(\.\d+)?", value):
            return False
        try:
            d = Decimal(value)
        except InvalidOperation:
            return False
        exponent = d.as_tuple().exponent
        decimals = -exponent if isinstance(exponent, int) and exponent < 0 else 0
        if self.scale is not None and decimals > self.scale:
            return False
        digits = len(d.as_tuple().digits)
        if self.precision is not None and digits > self.precision:
            return False
        return self._within_range(d)

    def _within_range(self, d: Decimal) -> bool:
        if self.min_value is not None and d < Decimal(self.min_value):
            return False
        return not (self.max_value is not None and d > Decimal(self.max_value))

    def _check_display_role(self, where: str) -> None:
        role, t = self.display_role, self.type
        if role is None:
            return
        fits = {
            DisplayRole.TITLE: t == LogicalType.TEXT,
            DisplayRole.MONEY: t == LogicalType.DECIMAL and self.currency is not None,
            DisplayRole.QUANTITY: t in (LogicalType.INTEGER, LogicalType.DECIMAL),
            DisplayRole.STATUS: t == LogicalType.ENUM,
            DisplayRole.DATE: t in (LogicalType.DATE, LogicalType.DATETIME),
        }[role]
        if not fits:
            raise _error(
                "invalid_display_role",
                "{where}: display role '{role}' doesn't fit type '{type}'",
                where=where,
                role=role.value,
                type=t.value,
            )


class Table(_Model):
    id: TableId
    key: MachineKey
    label: Label
    description: Description | None = None
    icon: IconName | None = None  # a Lucide icon name, e.g. "users"
    fields: Annotated[list[FieldDef], Field(min_length=1, max_length=MAX_FIELDS_PER_TABLE)]
    # The ready-made reports the design chose for this table (sales_summary, top_products,
    # who_owes, stock_levels, expenses). None: worked out from the structure alone.
    starters: (
        list[Literal["sales_summary", "top_products", "who_owes", "stock_levels", "expenses"]]
        | None
    ) = None

    @model_validator(mode="after")
    def _check_fields(self) -> "Table":
        _reserved_key_check(self.key, "Table")
        keys = [f.key for f in self.fields]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise _error(
                "duplicate_key",
                "Table '{table}' has duplicate field keys: {keys}",
                table=self.key,
                keys=", ".join(duplicates),
            )
        titles = [f.key for f in self.fields if f.display_role == DisplayRole.TITLE]
        if len(titles) > 1:
            raise _error(
                "multiple_title_fields",
                "Table '{table}' has more than one title field",
                table=self.key,
            )
        return self

    def field_by_id(self, field_id: str) -> FieldDef | None:
        return next((f for f in self.fields if f.id == field_id), None)


class Relationship(_Model):
    """A link from a reference field on one table to a record in another.

    ``to_field`` is omitted when the link points at the target record itself (the usual
    case); when set, it must be a unique field on the target table.
    """

    id: RelationshipId
    from_table: TableId
    from_field: FieldId
    to_table: TableId
    to_field: FieldId | None = None
    cardinality: Cardinality = Cardinality.MANY_TO_ONE
    optional: bool
    on_delete: DeletePolicy = DeletePolicy.RESTRICT
    description: Label  # a plain sentence: "Each sale belongs to one customer"
    # The source records are the target's lines (ADR-31), such as the items on a receipt:
    # entered and shown inside it, and deleted with it.
    lines: bool = False

    @model_validator(mode="after")
    def _check_policy(self) -> "Relationship":
        if self.lines and (
            self.optional
            or self.on_delete != DeletePolicy.CASCADE
            or self.cardinality != Cardinality.MANY_TO_ONE
            or self.to_field is not None
        ):
            raise _error(
                "invalid_lines",
                "Relationship '{id}': lines must be a required many-to-one link to the "
                "record itself, deleted with it",
                id=self.id,
            )
        if self.on_delete == DeletePolicy.SET_NULL and not self.optional:
            raise _error(
                "invalid_delete_policy",
                "Relationship '{id}': set_null needs an optional relationship",
                id=self.id,
            )
        return self


class CountOf(_Model):
    """How a number is read from words: how many ``word`` a cell such as "5 ripe 5 unripe"
    or "all ripe" says there are (``apps.ingestion.counts``). ``kinds`` are the words the
    column counts; ``total_column`` holds the row's whole quantity."""

    word: Label
    kinds: Annotated[list[Label], Field(min_length=1, max_length=20)]
    total_column: Label | None = None


class SourceMapping(_Model):
    """Links one column of an uploaded file to a field (spec section 8)."""

    id: MappingId
    source_file: Label
    sheet: Label | None = None
    column: Label
    table: TableId
    field: FieldId
    transform: Transform = Transform.NONE
    # Set when the field counts one kind of thing written in the column's text.
    count: CountOf | None = None


class SSD(_Model):
    """A complete Syntropy Schema Definition document."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        title="SSD",
    )

    spec_version: Literal["1.0"]
    # The envelope below is stamped by the registry; hand-written drafts may leave it out.
    workspace_id: UUID | None = None
    version: Annotated[int, Field(ge=1)] | None = None
    status: Literal["draft", "published", "superseded"] = "draft"
    tables: Annotated[list[Table], Field(min_length=1, max_length=MAX_TABLES)]
    relationships: Annotated[list[Relationship], Field(max_length=MAX_RELATIONSHIPS)] = []
    source_mappings: Annotated[list[SourceMapping], Field(max_length=MAX_SOURCE_MAPPINGS)] = []

    @model_validator(mode="after")
    def _check_document(self) -> "SSD":
        self._check_unique_ids()
        tables = {t.id: t for t in self.tables}
        self._check_unique_table_keys()
        self._check_relationships(tables)
        self._check_mappings(tables)
        self._check_balances(tables)
        self._check_rules(tables)
        return self

    def _check_unique_ids(self) -> None:
        ids: list[str] = []
        for t in self.tables:
            ids.append(t.id)
            ids.extend(f.id for f in t.fields)
        ids.extend(r.id for r in self.relationships)
        ids.extend(m.id for m in self.source_mappings)
        seen: set[str] = set()
        for i in ids:
            if i in seen:
                raise _error("duplicate_id", "ID '{id}' is used more than once", id=i)
            seen.add(i)

    def _check_unique_table_keys(self) -> None:
        keys = [t.key for t in self.tables]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise _error(
                "duplicate_key", "Duplicate table keys: {keys}", keys=", ".join(duplicates)
            )

    def _check_relationships(self, tables: dict[str, Table]) -> None:
        linked_fields: set[str] = set()
        for rel in self.relationships:
            source = tables.get(rel.from_table)
            target = tables.get(rel.to_table)
            if source is None or target is None:
                raise _error(
                    "unknown_reference",
                    "Relationship '{id}' points at a table that doesn't exist",
                    id=rel.id,
                )
            field = source.field_by_id(rel.from_field)
            if field is None:
                raise _error(
                    "unknown_reference",
                    "Relationship '{id}': field '{field}' is not on table '{table}'",
                    id=rel.id,
                    field=rel.from_field,
                    table=source.key,
                )
            if field.type != LogicalType.REFERENCE:
                raise _error(
                    "invalid_relationship",
                    "Relationship '{id}': '{field}' must be a reference field",
                    id=rel.id,
                    field=field.key,
                )
            if rel.from_field in linked_fields:
                raise _error(
                    "invalid_relationship",
                    "Field '{field}' is used by more than one relationship",
                    field=field.key,
                )
            linked_fields.add(rel.from_field)
            if rel.optional == field.required:
                raise _error(
                    "invalid_relationship",
                    "Relationship '{id}': optional must be the opposite of '{field}'.required",
                    id=rel.id,
                    field=field.key,
                )
            if rel.cardinality == Cardinality.ONE_TO_ONE and not field.unique:
                raise _error(
                    "invalid_relationship",
                    "Relationship '{id}': one_to_one needs '{field}' to be unique",
                    id=rel.id,
                    field=field.key,
                )
            if rel.to_field is not None:
                target_field = target.field_by_id(rel.to_field)
                if target_field is None:
                    raise _error(
                        "unknown_reference",
                        "Relationship '{id}': field '{field}' is not on table '{table}'",
                        id=rel.id,
                        field=rel.to_field,
                        table=target.key,
                    )
                if not target_field.unique:
                    raise _error(
                        "invalid_relationship",
                        "Relationship '{id}': target field '{field}' must be unique",
                        id=rel.id,
                        field=target_field.key,
                    )

        for table in self.tables:
            for field in table.fields:
                if field.type == LogicalType.REFERENCE and field.id not in linked_fields:
                    raise _error(
                        "orphan_reference_field",
                        "Reference field '{table}.{field}' has no relationship",
                        table=table.key,
                        field=field.key,
                    )

    def _check_mappings(self, tables: dict[str, Table]) -> None:
        for mapping in self.source_mappings:
            table = tables.get(mapping.table)
            if table is None or table.field_by_id(mapping.field) is None:
                raise _error(
                    "unknown_reference",
                    "Source mapping '{id}' points at a table or field that doesn't exist",
                    id=mapping.id,
                )

    def _check_balances(self, tables: dict[str, Table]) -> None:
        numeric = (LogicalType.INTEGER, LogicalType.DECIMAL)
        rels = {r.from_field: r for r in self.relationships}
        for table in self.tables:
            for field in table.fields:
                balance = field.balance
                if balance is None:
                    continue
                where = f"Field '{table.key}.{field.key}'"
                start = table.field_by_id(balance.start)
                if start is None or start.type not in numeric or start.balance is not None:
                    raise _error(
                        "invalid_balance",
                        "{where}: the starting field must be a typed-in number on the same table",
                        where=where,
                    )
                for move in [*balance.add, *balance.subtract]:
                    rel = rels.get(move.via)
                    source = tables.get(rel.from_table) if rel is not None else None
                    amount = source.field_by_id(move.amount) if source is not None else None
                    arrives = rel.to_table if rel is not None else None
                    if move.then is not None:
                        hop = rels.get(move.then)
                        ok = (
                            rel is not None
                            and hop is not None
                            and hop.from_table == rel.to_table
                            and hop.to_field is None
                        )
                        arrives = hop.to_table if ok else None  # type: ignore[union-attr]
                    if move.where is not None and source is not None:
                        _RuleChecker(self, tables, rels, where).cond(source, move.where, live=False)
                    if (
                        rel is None
                        or arrives != table.id
                        or rel.to_field is not None
                        or amount is None
                        or amount.type not in numeric
                        or amount.balance is not None
                    ):
                        raise _error(
                            "invalid_balance",
                            "{where}: each movement must be a typed-in number on a table "
                            "that links here",
                            where=where,
                        )
        for mapping in self.source_mappings:
            table = tables[mapping.table]
            field = table.field_by_id(mapping.field)
            if field is not None and field.balance is not None:
                raise _error(
                    "invalid_balance",
                    "Source mapping '{id}' points at a worked-out field",
                    id=mapping.id,
                )

    def _check_rules(self, tables: dict[str, Table]) -> None:
        rels = {r.from_field: r for r in self.relationships}
        owner = {f.id: t for t in self.tables for f in t.fields}
        edges: dict[str, set[str]] = {}
        for table in self.tables:
            for field in table.fields:
                if field.rule is not None:
                    where = f"Field '{table.key}.{field.key}'"
                    edges[field.id] = _RuleChecker(self, tables, rels, where).check(table, field)
                elif field.balance is not None:
                    edges[field.id] = {
                        m.amount for m in [*field.balance.add, *field.balance.subtract]
                    } | {field.balance.start}
        # A worked-out field can't depend on itself, however far round.
        state: dict[str, int] = {}

        def visit(fid: str) -> None:
            state[fid] = 1
            for nxt in edges.get(fid, ()):
                if state.get(nxt) == 1:
                    t = owner[fid]
                    raise _error(
                        "invalid_rule",
                        "Field '{table}.{field}' is worked out from itself",
                        table=t.key,
                        field=t.field_by_id(fid).key,  # type: ignore[union-attr]
                    )
                if nxt not in state:
                    visit(nxt)
            state[fid] = 2

        for fid in edges:
            if fid not in state:
                visit(fid)
        # A source mapping may point at a live worked-out field: it records which column the
        # rule replaces (and was checked against); imports leave such columns out.

    def computed_fields(self) -> list[tuple[Table, FieldDef]]:
        """Every field worked out when read (balances and live rules), with its table."""
        return [(t, f) for t in self.tables for f in t.fields if f.computed]

    def balance_fields(self) -> list[tuple[Table, FieldDef]]:
        """Every worked-out field, with its table."""
        return [(t, f) for t in self.tables for f in t.fields if f.balance is not None]

    # Lookups used by the registry and, later, the storage and query engines.

    def table_by_id(self, table_id: str) -> Table | None:
        return next((t for t in self.tables if t.id == table_id), None)

    def table_by_key(self, key: str) -> Table | None:
        return next((t for t in self.tables if t.key == key), None)


_NUMERIC = (LogicalType.INTEGER, LogicalType.DECIMAL)
_ORDERABLE = (*_NUMERIC, LogicalType.DATE, LogicalType.DATETIME)
_ALLOWED_REFS = (
    *_NUMERIC,
    LogicalType.TEXT,
    LogicalType.ENUM,
    LogicalType.DATE,
    LogicalType.BOOLEAN,
)


class _RuleChecker:
    """Checks one rule against the document: every field and link it names must exist and
    fit. Returns the IDs of the fields the rule reads (for the loop check)."""

    def __init__(self, ssd: "SSD", tables: dict[str, Table], rels: dict, where: str):
        self.ssd, self.tables, self.rels, self.where = ssd, tables, rels, where
        self.read: set[str] = set()

    def fail(self, reason: str) -> PydanticCustomError:
        return _error("invalid_rule", "{where}: {reason}", where=self.where, reason=reason)

    def check(self, table: Table, field: FieldDef) -> set[str]:
        rule = field.rule
        if rule is None:
            return self.read
        if rule.kind == "total":
            rel = self.rels.get(rule.via)
            arrives = rel.to_table if rel is not None else None
            if rule.then is not None:
                hop = self.rels.get(rule.then)
                ok = rel is not None and hop is not None and hop.from_table == rel.to_table
                arrives = hop.to_table if ok and hop.to_field is None else None  # type: ignore[union-attr]
            if rel is None or arrives != table.id or rel.to_field is not None:
                raise self.fail("a total must add up records in a table that links here")
            source = self.tables[rel.from_table]
            if rule.agg == "latest":
                numeric = self.expr(source, rule.of, live=True)  # type: ignore[arg-type]
                if (field.type in _NUMERIC) != numeric:
                    raise self.fail("a latest value must be the same kind as its field")
                if field.type == LogicalType.ENUM:
                    raise self.fail("a latest value can't be a list of choices yet")
                if rule.order_by is not None:
                    order = source.field_by_id(rule.order_by)
                    if order is None or order.type not in _ORDERABLE:
                        raise self.fail("a latest value is ordered by a date or a number")
            elif rule.of is not None and not self.expr(source, rule.of, live=True):
                raise self.fail("a total can only add up numbers")
            if rule.where is not None:
                self.cond(source, rule.where, live=True)
            return self.read
        if field.type == LogicalType.REFERENCE:
            return self._link_fill(table, field)
        live = rule.kind == "formula"
        numeric = self.expr(table, rule.expr, live=live)  # type: ignore[arg-type]
        if field.type in _NUMERIC and not numeric:
            raise self.fail("a number field needs a rule that gives a number")
        if field.type in (LogicalType.TEXT, LogicalType.ENUM):
            for leaf in rule_lang.results(rule.expr):  # type: ignore[arg-type]
                if field.type == LogicalType.ENUM:
                    keys = {o.key for o in field.options or []}
                    if "text" not in leaf or leaf["text"] not in keys:
                        raise self.fail("each result of an enum rule must be one of its options")
                elif self._numeric_leaf(table, leaf):
                    raise self.fail("a text field needs a rule that gives text")
        return self.read

    def _link_fill(self, table: Table, field: FieldDef) -> set[str]:
        """A link filled in from a linked record's own link to the same table:
        ``{"field": <that record's link>, "via": <this record's link>}``."""
        expr = field.rule.expr or {}  # type: ignore[union-attr]
        own = self.rels.get(field.id)
        via = self.rels.get(expr.get("via")) if set(expr) == {"field", "via"} else None
        hop = self.rels.get(expr.get("field"))
        if (
            own is None
            or via is None
            or hop is None
            or via.from_table != table.id
            or hop.from_table != via.to_table
            or hop.to_table != own.to_table
            or any(r.to_field is not None for r in (own, via, hop))
        ):
            raise self.fail(
                "a link is filled in from the same kind of link on a record it links to"
            )
        self.read.add(hop.from_field)
        return self.read

    def _numeric_leaf(self, table: Table, leaf: dict) -> bool:
        return rule_lang.is_numeric(leaf, lambda r: self.ref(table, r, live=True).type in _NUMERIC)

    def ref(self, table: Table, ref: rule_lang.Ref, *, live: bool) -> FieldDef:
        here = table
        if ref.via is not None:
            link = table.field_by_id(ref.via)
            rel = self.rels.get(ref.via)
            if link is None or rel is None or rel.to_field is not None:
                raise self.fail(f"'{ref.via}' is not a link on this table")
            here = self.tables[rel.to_table]
        target = here.field_by_id(ref.field)
        if target is None:
            raise self.fail(f"'{ref.field}' is not a field of {here.label}")
        if target.type not in _ALLOWED_REFS:
            raise self.fail(f"a rule can't read the {target.type.value} field '{target.label}'")
        self.read.add(target.id)
        return target

    def expr(self, table: Table, expr: dict, *, live: bool) -> bool:
        for r in rule_lang.refs(expr):
            self.ref(table, r, live=live)
        self._conds(table, expr, live)
        if "op" in expr:
            for arg in expr["args"]:
                if not self.expr(table, arg, live=live):
                    raise self.fail("arithmetic needs numbers")
        return rule_lang.is_numeric(expr, lambda r: self.ref(table, r, live=live).type in _NUMERIC)

    def _conds(self, table: Table, expr: dict, live: bool) -> None:
        for case in expr.get("if", []):
            self.cond(table, case["when"], live=live)
            self._conds(table, case["then"], live)
        if "if" in expr:
            self._conds(table, expr["else"], live)

    def cond(self, table: Table, cond: dict, *, live: bool) -> None:
        for r in rule_lang.cond_refs(cond):
            self.ref(table, r, live=live)
        for key in ("all", "any"):
            for part in cond.get(key, []):
                self.cond(table, part, live=live)
        if "not" in cond:
            self.cond(table, cond["not"], live=live)
        left = cond.get("left")
        if left is not None and "field" in left and cond.get("is") in rule_lang.MEMBERSHIP:
            target = self.ref(table, rule_lang.Ref(left["field"], left.get("via")), live=live)
            if target.type == LogicalType.ENUM:
                keys = {o.key for o in target.options or []}
                unknown = [v for v in cond["values"] if v not in keys]
                if unknown:
                    raise self.fail(f"{unknown[0]!r} is not an option of '{target.label}'")


def _parses(parser, value: str) -> bool:
    try:
        parser(value)
    except ValueError:
        return False
    return True
