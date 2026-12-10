"""The query AST: one typed structure for Ask, the query builder, reports and insights.

Spec section 10. A query names a base table and refers to fields by SSD field ID. ``via``
follows link fields outward from the base table (a sale's customer, then the customer's
area), along relationships the SSD defines and nothing else. Every link is many-to-one or
one-to-one, so following one never multiplies rows and totals stay right.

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


class Where(_Strict):
    all: list[Condition | Where] | None = None
    any: list[Condition | Where] | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> Where:
        if (self.all is None) == (self.any is None):
            raise ValueError('Use either "all" or "any".')
        return self

    @property
    def children(self) -> list[Condition | Where]:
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


class Sort(_Strict):
    by: Annotated[str, StringConstraints(pattern=r"^(g|m|s)\d{1,2}$")]
    dir: Literal["asc", "desc"] = "asc"


class QuerySpec(_Strict):
    table: TableId
    where: Where | None = None
    select: list[FieldRef] = Field(default_factory=list, max_length=MAX_SELECT)
    group_by: list[GroupBy] = Field(default_factory=list, max_length=MAX_GROUP_BY)
    measures: list[Measure] = Field(default_factory=list, max_length=MAX_MEASURES)
    order_by: list[Sort] = Field(default_factory=list, max_length=4)
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)

    @model_validator(mode="after")
    def _shape(self) -> QuerySpec:
        if self.group_by and not self.measures:
            raise ValueError("Grouping needs at least one measure.")
        if self.measures and self.select:
            raise ValueError("Use select for a list of records, or measures for a summary.")
        if self.where is not None:
            count = _count(self.where, 1)
            if count > MAX_CONDITIONS:
                raise ValueError(f"At most {MAX_CONDITIONS} conditions.")
        keys = {f"g{i}" for i in range(len(self.group_by))}
        keys |= {f"m{i}" for i in range(len(self.measures))}
        keys |= {f"s{i}" for i in range(len(self.select))}
        for sort in self.order_by:
            if (self.select or not self.measures) and not sort.by.startswith("s"):
                raise ValueError("Sort a list of records by a selected field (s0, s1...).")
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
        total += _count(child, depth + 1) if isinstance(child, Where) else 1
    return total


Where.model_rebuild()
