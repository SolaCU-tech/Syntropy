"""The query AST: one typed structure for Ask, the query builder, reports and insights.

Spec section 10. A query names a base table and refers to fields by SSD field ID. ``via``
follows link fields outward from the base table (a sale's customer, then the customer's
area), along relationships the SSD defines and nothing else. Every link is many-to-one or
one-to-one, so following one never multiplies rows and totals stay right.

``related`` goes the other way (ADR-33): from a base record to the records of another table
that point at it, through a link field of that table ("a client's credit sales") or, where
no link exists, by matching a field's value ("Credit sales whose client name is this
client's name"). It is used in two places, and in neither can it repeat a base row:

* a **related condition** in ``where``: has none, has at least one, or a count or total of
  those records compared with a number ("clients who never used credit");
* a **related column** in a list of records: a count or total of each record's related
  records, zero when there are none ("each client with their number of credit sales").

Two shapes:

* **Rows**: no measures. ``select`` picks the fields to show; ``limit`` caps the rows.
* **Summary**: one or more ``measures`` (count, sum, average, ...), optionally grouped by
  fields or date buckets. With no ``group_by`` it is one row of totals.

Example, "who owes me the most?" on a sales table::

    {"table": "tbl_sales",
     "where": {"all": [{"field": "fld_sale_payment_status", "op": "in",
                        "value": ["unpaid", "part_paid"]}]},
     "group_by": [{"field": "fld_sale_customer"}],
     "measures": [{"agg": "sum", "field": "fld_sale_total_amount"}],
     "order_by": [{"by": "m0", "dir": "desc"}],
     "limit": 10}

This module only checks the shape. ``compiler.py`` checks it against the workspace's SSD
(that fields exist, types suit the operator or aggregate) and builds the SQL.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

MAX_VIA = 2  # links to follow from the base table
MAX_GROUP_BY = 3
MAX_MEASURES = 6
MAX_SELECT = 20
MAX_CONDITIONS = 20
MAX_DEPTH = 3  # nesting of all/any
MAX_RELATED = 3  # related conditions and columns in one query
MAX_LIMIT = 1000
DEFAULT_LIMIT = 100

TableId = Annotated[str, StringConstraints(pattern=r"^tbl_[a-z0-9_]{3,48}$")]
FieldId = Annotated[str, StringConstraints(pattern=r"^fld_[a-z0-9_]{3,48}$")]

Operator = Literal[
    "eq",
    "neq",
    "gt",
    "gte",
    "lt",
    "lte",
    "in",
    "not_in",
    "contains",
    "starts_with",
    "is_empty",
    "not_empty",
    "in_period",
]
RelatedOp = Literal["none", "any", "eq", "gt", "gte", "lt", "lte"]
Bucket = Literal["day", "week", "month", "quarter", "year"]
Aggregate = Literal["count", "count_distinct", "sum", "avg", "min", "max"]
Period = Literal[
    "today",
    "yesterday",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "this_quarter",
    "last_quarter",
    "this_year",
    "last_year",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "last_365_days",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FieldRef(_Strict):
    field: FieldId
    via: list[FieldId] = Field(default_factory=list, max_length=MAX_VIA)


class Condition(FieldRef):
    op: Operator
    value: Any = None


class Related(_Strict):
    """Records of ``table`` that belong to the base record: by ``link`` (the related table's
    link field to the base table), or by ``on`` (a field of the related table) holding the
    same value as ``to`` (a field of the base table; its title when left out), compared
    without case or extra spaces. ``where`` narrows the related records; it can't itself hold
    related conditions."""

    table: TableId
    link: FieldId | None = None
    on: FieldId | None = None
    to: FieldId | None = None
    where: Where | None = None

    @model_validator(mode="after")
    def _one_way(self) -> Related:
        if (self.link is None) == (self.on is None):
            raise ValueError('Give either "link" or "on".')
        if self.to is not None and self.on is None:
            raise ValueError('"to" goes with "on".')
        if self.where is not None and _has_related(self.where):
            raise ValueError("Related records can't have related conditions of their own.")
        return self


class RelatedCondition(_Strict):
    """The base record has none, any, or a number (``agg`` of ``field``, a count by
    default) of related records, compared with ``value``."""

    related: Related
    has: RelatedOp
    agg: Aggregate = "count"
    field: FieldId | None = None
    value: Any = None

    @model_validator(mode="after")
    def _shape(self) -> RelatedCondition:
        if self.has in ("none", "any"):
            if self.field is not None or self.agg != "count":
                raise ValueError(f'"{self.has}" counts records; leave out agg and field.')
            return self
        if self.agg != "count" and self.field is None:
            raise ValueError(f"'{self.agg}' needs a field.")
        if self.value is None or isinstance(self.value, (list, dict, bool)):
            raise ValueError("Give one value to compare with.")
        return self


class RelatedMeasure(_Strict):
    """A column in a list of records: ``agg`` of the related records' ``field``."""

    related: Related
    agg: Aggregate = "count"
    field: FieldId | None = None

    @model_validator(mode="after")
    def _field_needed(self) -> RelatedMeasure:
        if self.agg != "count" and self.field is None:
            raise ValueError(f"'{self.agg}' needs a field.")
        return self


class Where(_Strict):
    all: list[Condition | RelatedCondition | Where] | None = None
    any: list[Condition | RelatedCondition | Where] | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> Where:
        if (self.all is None) == (self.any is None):
            raise ValueError('Use either "all" or "any".')
        return self

    @property
    def children(self) -> list[Condition | RelatedCondition | Where]:
        return self.all if self.all is not None else self.any or []


class GroupBy(FieldRef):
    bucket: Bucket | None = None


class Measure(_Strict):
    agg: Aggregate
    field: FieldId | None = None
    via: list[FieldId] = Field(default_factory=list, max_length=MAX_VIA)

    @model_validator(mode="after")
    def _field_needed(self) -> Measure:
        if self.agg != "count" and self.field is None:
            raise ValueError(f"'{self.agg}' needs a field.")
        if self.field is None and self.via:
            raise ValueError("A count of records can't follow a link.")
        return self


MAX_CALCS = 4
MAX_CALC_DEPTH = 3
CalcNumber = Annotated[str, StringConstraints(pattern=r"^-?\d{1,12}(\.\d{1,6})?$")]


class MeasureTerm(_Strict):
    """A measure of the same query, by its place in ``measures`` (0 is m0)."""

    measure: int = Field(ge=0, lt=MAX_MEASURES)


class NumberTerm(_Strict):
    number: CalcNumber


class CalcExpr(_Strict):
    """Arithmetic over the query's measures: ``left op right``. Dividing by zero gives no
    value rather than an error."""

    op: Literal["+", "-", "*", "/"]
    left: MeasureTerm | NumberTerm | CalcExpr
    right: MeasureTerm | NumberTerm | CalcExpr


class Calc(_Strict):
    """A worked-out measure (Phase 7): profit as total sales minus total costs, margin as
    profit over sales, average price as total amount over total quantity. Worked out by the
    database from the summary's own measures, so its totals are right at every level."""

    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    expr: CalcExpr
    format: Literal["number", "money", "percent"] = "number"


def _calc_terms(expr: CalcExpr, depth: int = 1) -> list[int]:
    if depth > MAX_CALC_DEPTH:
        raise ValueError(f"A worked-out measure can nest at most {MAX_CALC_DEPTH} deep.")
    out: list[int] = []
    for term in (expr.left, expr.right):
        if isinstance(term, MeasureTerm):
            out.append(term.measure)
        elif isinstance(term, CalcExpr):
            out += _calc_terms(term, depth + 1)
    return out


class Sort(_Strict):
    by: Annotated[str, StringConstraints(pattern=r"^(g|m|s|r|c)\d{1,2}$")]
    dir: Literal["asc", "desc"] = "asc"


class QuerySpec(_Strict):
    table: TableId
    where: Where | None = None
    select: list[FieldRef] = Field(default_factory=list, max_length=MAX_SELECT)
    group_by: list[GroupBy] = Field(default_factory=list, max_length=MAX_GROUP_BY)
    measures: list[Measure] = Field(default_factory=list, max_length=MAX_MEASURES)
    related: list[RelatedMeasure] = Field(default_factory=list, max_length=MAX_RELATED)
    calcs: list[Calc] = Field(default_factory=list, max_length=MAX_CALCS)
    order_by: list[Sort] = Field(default_factory=list, max_length=4)
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)

    @model_validator(mode="after")
    def _shape(self) -> QuerySpec:
        if self.group_by and not self.measures:
            raise ValueError("Grouping needs at least one measure.")
        if self.measures and self.select:
            raise ValueError("Use select for a list of records, or measures for a summary.")
        if self.measures and self.related:
            raise ValueError("Related columns go in a list of records, not a summary.")
        if self.calcs and not self.measures:
            raise ValueError("Worked-out measures are made from the summary's measures.")
        for calc in self.calcs:
            used = _calc_terms(calc.expr)
            if not used:
                raise ValueError(f"{calc.label} needs at least one measure.")
            if any(i >= len(self.measures) for i in used):
                raise ValueError(f"{calc.label} uses a measure the summary doesn't have.")
        related = len(self.related)
        if self.where is not None:
            count = _count(self.where, 1)
            if count > MAX_CONDITIONS:
                raise ValueError(f"At most {MAX_CONDITIONS} conditions.")
            related += _count_related(self.where)
        if related > MAX_RELATED:
            raise ValueError(f"At most {MAX_RELATED} related conditions and columns.")
        keys = {f"g{i}" for i in range(len(self.group_by))}
        keys |= {f"m{i}" for i in range(len(self.measures))}
        keys |= {f"s{i}" for i in range(len(self.select))}
        keys |= {f"r{i}" for i in range(len(self.related))}
        keys |= {f"c{i}" for i in range(len(self.calcs))}
        for sort in self.order_by:
            if (self.select or not self.measures) and sort.by[0] not in "sr":
                raise ValueError(
                    "Sort a list of records by a selected field or related column (s0, s1, r0...)."
                )
            if sort.by not in keys and not (sort.by.startswith("s") and not self.select):
                raise ValueError(f"Nothing to sort by called '{sort.by}'.")
        return self

    @property
    def is_summary(self) -> bool:
        return bool(self.measures)


def _count(where: Where, depth: int) -> int:
    if depth > MAX_DEPTH:
        raise ValueError(f"Conditions can nest at most {MAX_DEPTH} deep.")
    total = 0
    for child in where.children:
        if isinstance(child, Where):
            total += _count(child, depth + 1)
        elif isinstance(child, RelatedCondition) and child.related.where is not None:
            total += 1 + _count(child.related.where, depth + 1)
        else:
            total += 1
    return total


def _count_related(where: Where) -> int:
    total = 0
    for child in where.children:
        if isinstance(child, Where):
            total += _count_related(child)
        elif isinstance(child, RelatedCondition):
            total += 1
    return total


def _has_related(where: Where) -> bool:
    return _count_related(where) > 0


CalcExpr.model_rebuild()
Related.model_rebuild()
RelatedCondition.model_rebuild()
Where.model_rebuild()
