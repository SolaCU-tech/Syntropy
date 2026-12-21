"""Check a QuerySpec against the workspace's SSD and compile it to parameterised SQL.

Spec section 10: the backend validates fields, types, allowed joins and budgets, then
compiles parameterised SQL. Nothing from the request is ever written into SQL text: table,
field and relationship IDs are looked up in the published SSD and passed as parameters,
operators and aggregates come from fixed tables, and values are canonicalized with the same
code that validates record writes.

Every query is scoped to one workspace and one base table (``t0``). Each ``via`` path adds a
LEFT JOIN through ``record_relationships`` to the linked table, matched on workspace,
relationship and target table. Links are many-to-one or one-to-one, so joins never repeat a
base row. Related records (ADR-33) go the other way, to the records that point at a base
record, but only inside EXISTS tests and per-record subqueries, so they never repeat a base
row either. GROUP BY and ORDER BY use output positions, so an expression with parameters never
has to match itself textually.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from apps.schema_registry.ssd import SSD, FieldDef, LogicalType, Table
from apps.storage.computed import computed_sql
from apps.storage.filters import MAX_IN_VALUES, OPERATORS, _clean_value, _escape_like
from apps.storage.schema import ActiveSchema
from apps.storage.values import _Invalid

from .spec import (
    Calc,
    CalcExpr,
    Condition,
    FieldRef,
    GroupBy,
    Measure,
    MeasureTerm,
    QuerySpec,
    Related,
    RelatedCondition,
    RelatedMeasure,
    Where,
)

NUMERIC = {LogicalType.INTEGER, LogicalType.DECIMAL}
ORDERED = NUMERIC | {LogicalType.DATE, LogicalType.DATETIME}
DATED = {LogicalType.DATE, LogicalType.DATETIME}
DEFAULT_SELECT = 8

_SQL_OPS = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
_AGG_SQL = {"sum": "SUM", "avg": "AVG", "min": "MIN", "max": "MAX"}
_AGG_WORDS = {
    "sum": "Total",
    "avg": "Average",
    "min": "Lowest",
    "max": "Highest",
    "count_distinct": "Number of different",
}


class QueryError(Exception):
    """The query can't run as asked; ``details`` maps a place in it to plain messages."""

    def __init__(self, details: dict[str, list[str]]):
        self.details = details
        super().__init__(str(details))


@dataclass
class Column:
    key: str
    label: str
    role: str  # "dimension" | "measure" | "field"
    type: str  # a logical type, "money", "count" or "period"
    field_id: str | None = None
    table_id: str | None = None
    currency: str | None = None
    scale: int | None = None
    bucket: str | None = None
    agg: str | None = None
    # Reference columns carry {"id", "title"} values.
    output: list[str] = field(default_factory=list)  # SQL output names for this column


@dataclass
class Compiled:
    sql: str
    params: list[Any]
    columns: list[Column]
    limit: int


@dataclass
class _Join:
    alias: str
    table: Table
    links: str = ""  # the record_relationships alias that reached this table


# Value matching (ADR-33) ignores case and repeated or surrounding spaces.
def _normalized(expr: str) -> str:
    return f"lower(regexp_replace(btrim({expr}), '\\s+', ' ', 'g'))"


class _Compiler:
    def __init__(
        self,
        schema: ActiveSchema,
        workspace_id: Any,
        timezone: str,
        today: date,
        allowed: frozenset[str] | None = None,
        prefix: str = "",
    ):
        self.schema = schema
        # Aliases start with the prefix, so a related-records subquery (ADR-33) can't clash
        # with the query around it. Its base is still the outer t0's workspace.
        self.prefix = prefix
        self.related_count = 0
        self.ssd = schema.ssd
        # Table access (spec section 5): None means every table. A member limited to some
        # tables can still see the names of records their tables link to (a sale's
        # customer), but not the other fields of those records.
        self.allowed = allowed
        self.titles = titles_readable(schema.ssd, allowed)
        self.workspace_id = workspace_id
        self.tz = ZoneInfo(timezone)
        self.today = today
        self.joins: dict[tuple[str, ...], _Join] = {}
        self.join_sql: list[str] = []
        self.join_params: list[Any] = []

    # --- fields and joins -----------------------------------------------------------------

    def resolve(self, ref: FieldRef | Measure, where: str) -> tuple[_Join, FieldDef]:
        """The table alias and field a reference points at, adding joins for ``via``."""
        current = self.joins[()]
        path: tuple[str, ...] = ()
        for step in ref.via:
            link = current.table.field_by_id(step)
            if link is None or link.type != LogicalType.REFERENCE:
                raise QueryError({where: [f"'{step}' isn't a link in {current.table.label}."]})
            path = (*path, step)
            current = self.join(path, current, link)
        f = current.table.field_by_id(ref.field or "")
        if f is None:
            raise QueryError({where: [f"{current.table.label} has no field '{ref.field}'."]})
        return current, f

    def join(
        self, path: tuple[str, ...], parent: _Join, link: FieldDef, *, titles_only: bool = False
    ) -> _Join:
        if path in self.joins:
            joined = self.joins[path]
            self.check_access(joined.table, titles_only=titles_only)
            return joined
        rel = self.schema.relationship_by_field.get(link.id)
        target = self.ssd.table_by_id(rel.to_table) if rel else None
        if rel is None or target is None:
            raise QueryError({"via": [f"'{link.label}' doesn't link to a table."]})
        self.check_access(target, titles_only=titles_only)
        n = len(self.joins)
        alias, links = f"{self.prefix}t{n}", f"{self.prefix}l{n}"
        self.join_sql.append(
            f"LEFT JOIN record_relationships {links} ON {links}.workspace_id = t0.workspace_id "
            f"AND {links}.from_record_id = {parent.alias}.id AND {links}.relationship_id = %s "
            f"LEFT JOIN business_records {alias} ON {alias}.workspace_id = t0.workspace_id "
            f"AND {alias}.table_id = %s AND {alias}.id = {links}.to_record_id"
        )
        self.join_params += [rel.id, target.id]
        joined = _Join(alias, target, links)
        self.joins[path] = joined
        return joined

    def link_target(self, ref: FieldRef, where: str) -> tuple[str, _Join]:
        """For a reference field: the link alias (its to_record_id) and the joined table."""
        _parent, f = self.resolve(ref, where)
        path = (*ref.via, f.id)
        parent = self.joins[tuple(ref.via)]
        joined = self.join(path, parent, f, titles_only=True)
        return joined.links, joined

    def check_access(self, table: Table, *, titles_only: bool = False) -> None:
        if self.allowed is None or table.id in self.allowed:
            return
        if titles_only and table.id in self.titles:
            return
        raise QueryError({"table": [f"You don't have access to {table.label}."]})

    def value(self, alias: str, f: FieldDef) -> tuple[str, list[Any]]:
        """The JSONB value as a typed SQL expression (computed for worked-out fields)."""
        if f.computed:
            sql, params = computed_sql(self.ssd, alias, f)
            if f.type == LogicalType.DATE:
                return f"({sql})::date", params
            return sql, params
        raw = f"({alias}.data ->> %s)"
        t = f.type
        if t in NUMERIC:
            return f"{raw}::numeric", [f.id]
        if t == LogicalType.DATE:
            return f"{raw}::date", [f.id]
        if t == LogicalType.DATETIME:
            return f"{raw}::timestamptz", [f.id]
        if t == LogicalType.BOOLEAN:
            return f"{raw}::boolean", [f.id]
        return raw, [f.id]

    # --- conditions -----------------------------------------------------------------------

    def where(self, node: Where, path: str) -> tuple[str, list[Any]]:
        parts, params = [], []
        for i, child in enumerate(node.children):
            if isinstance(child, Where):
                sql, p = self.where(child, f"{path}.{i}")
            elif isinstance(child, RelatedCondition):
                sql, p = self.related_condition(child, f"{path}.{i}")
            else:
                sql, p = self.condition(child, f"{path}.{i}")
            parts.append(f"({sql})")
            params += p
        joiner = " AND " if node.all is not None else " OR "
        return joiner.join(parts) or "TRUE", params

    def condition(self, c: Condition, where: str) -> tuple[str, list[Any]]:
        join, f = self.resolve(c, where)
        allowed = set(OPERATORS[f.type]) | ({"in_period"} if f.type in DATED else set())
        if f.type == LogicalType.TEXT:
            allowed |= {"in", "not_in"}
        if c.op not in allowed:
            raise QueryError({where: [f"Use one of: {', '.join(sorted(allowed))}."]})

        if f.type == LogicalType.REFERENCE:
            links, _target = self.link_target(c, where)
            if c.op == "is_empty":
                return f"{links}.to_record_id IS NULL", []
            if c.op == "not_empty":
                return f"{links}.to_record_id IS NOT NULL", []
            target = self.clean(f, c.value, where)
            return f"{links}.to_record_id = %s", [target]

        expr, ep = self.value(join.alias, f)
        if f.computed:
            # Worked out (ADR-29, ADR-32): present whenever the rule gives a value.
            present, pp = f"({expr}) IS NOT NULL", list(ep)
        else:
            present, pp = f"({join.alias}.data -> %s) IS NOT NULL", [f.id]
        if c.op == "is_empty":
            return f"NOT ({present})", pp
        if c.op == "not_empty":
            return present, pp

        if c.op == "in_period":
            start, end = self.period(c.value, where)
            if f.type == LogicalType.DATETIME:
                lo = datetime.combine(start, time.min, self.tz)
                hi = datetime.combine(end, time.min, self.tz)
                return f"{expr} >= %s AND {expr} < %s", [*ep, lo, *ep, hi]
            return f"{expr} >= %s AND {expr} < %s", [*ep, start, *ep, end]
        if c.op in ("in", "not_in"):
            values = c.value
            if not isinstance(values, list) or not values or len(values) > MAX_IN_VALUES:
                raise QueryError({where: [f"Give a list of 1 to {MAX_IN_VALUES} values."]})
            cleaned = [self.clean(f, v, where) for v in values]
            if f.type == LogicalType.TEXT:
                listed, lp = f"lower({expr}) = ANY(%s)", [*ep, [str(v).lower() for v in cleaned]]
            else:
                listed, lp = f"{expr} = ANY(%s)", [*ep, [str(v) for v in cleaned]]
            if c.op == "in":
                return listed, lp
            # "None of these" includes records where the field is empty, as "is not" does.
            return f"NOT ({present}) OR NOT ({listed})", [*pp, *lp]

        value = self.clean(f, c.value, where)
        if c.op in ("contains", "starts_with"):
            pattern = _escape_like(str(value).lower())
            pattern = f"%{pattern}%" if c.op == "contains" else f"{pattern}%"
            return f"lower({expr}) LIKE %s", [*ep, pattern]
        lhs, rhs = expr, "%s"
        if f.type == LogicalType.TEXT:
            lhs, rhs, value = f"lower({expr})", "%s", str(value).lower()
        elif f.type in NUMERIC:
            rhs, value = "%s::numeric", str(value)
        elif f.type == LogicalType.DATE:
            rhs = "%s::date"
        elif f.type == LogicalType.DATETIME:
            rhs = "%s::timestamptz"
        compared = f"{lhs} {_SQL_OPS[c.op]} {rhs}"
        if c.op == "neq":
            # "Not equal" includes records where the field is empty, as owners expect.
            return f"({compared}) OR NOT ({present})", [*ep, value, *pp]
        return f"({present}) AND {compared}", [*pp, *ep, value]

    def clean(self, f: FieldDef, raw: Any, where: str) -> Any:
        try:
            return _clean_value(f, raw)
        except _Invalid as exc:
            raise QueryError({where: [str(exc)]}) from None

    def period(self, name: Any, where: str) -> tuple[date, date]:
        """[start, end) of a named period, in the workspace's time zone."""
        try:
            return period_range(str(name), self.today)
        except ValueError:
            raise QueryError({where: [f"'{name}' isn't a period we know."]}) from None

    # --- related records (ADR-33) ---------------------------------------------------------

    def related_from(self, rel: Related, where: str) -> tuple[str, list[Any], _Compiler, Table]:
        """FROM ... WHERE ... of the records of ``rel.table`` that belong to the base record
        (t0), and the compiler that resolves their fields."""
        if self.prefix:
            raise QueryError({where: ["Related records can't have related records."]})
        base = self.joins[()].table
        table = self.ssd.table_by_id(rel.table)
        if table is None or (self.allowed is not None and table.id not in self.allowed):
            raise QueryError({where: [f"There's no table '{rel.table}'."]})
        n = self.related_count
        self.related_count += 1
        sub = _Compiler(
            self.schema, self.workspace_id, str(self.tz), self.today, self.allowed, f"r{n}_"
        )
        alias = f"r{n}_t0"
        sub.joins[()] = _Join(alias, table)
        match_params: list[Any] = []
        if rel.link is not None:
            link = table.field_by_id(rel.link)
            relationship = self.schema.relationship_by_field.get(rel.link)
            if link is None or link.type != LogicalType.REFERENCE or relationship is None:
                raise QueryError({where: [f"'{rel.link}' isn't a link in {table.label}."]})
            if relationship.to_table != base.id:
                raise QueryError({where: [f"{link.label} doesn't link to {base.label}."]})
            k = f"r{n}_k"
            match = (
                f"JOIN record_relationships {k} ON {k}.workspace_id = t0.workspace_id "
                f"AND {k}.from_record_id = {alias}.id AND {k}.relationship_id = %s "
                f"AND {k}.to_record_id = t0.id"
            )
            match_params = [relationship.id]
            on_sql, on_params = "TRUE", []
        else:
            on = table.field_by_id(rel.on or "")
            to = base.field_by_id(rel.to) if rel.to else _title_field(base)
            if on is None:
                raise QueryError({where: [f"{table.label} has no field '{rel.on}'."]})
            if to is None:
                raise QueryError({where: [f"Say which field of {base.label} to match ('to')."]})
            for f in (on, to):
                if f.type == LogicalType.REFERENCE or f.computed:
                    raise QueryError(
                        {where: [f"Match by a field holding a value; {f.label} isn't one."]}
                    )
            match = ""
            on_sql = f"{_normalized(f'{alias}.data ->> %s')} = {_normalized('t0.data ->> %s')}"
            on_params = [on.id, to.id]
        sub_sql, sub_params = ("TRUE", [])
        if rel.where is not None:
            sub_sql, sub_params = sub.where(rel.where, f"{where}.related.where")
        sql = (
            f"FROM business_records {alias} {match} "
            + " ".join(sub.join_sql)
            + f" WHERE {alias}.workspace_id = t0.workspace_id AND {alias}.table_id = %s"
            + f" AND ({on_sql}) AND ({sub_sql})"
        )
        params = [*match_params, *sub.join_params, table.id, *on_params, *sub_params]
        return sql, params, sub, table

    def related_value(
        self, item: RelatedCondition | RelatedMeasure, where: str
    ) -> tuple[str, list[Any], FieldDef | None, Table]:
        """A scalar subquery: ``agg`` over the base record's related records. Counts and
        sums are 0 when there are none."""
        from_sql, from_params, sub, table = self.related_from(item.related, where)
        f = None
        if item.agg == "count" and item.field is None:
            agg_sql, agg_params = "COUNT(*)", []
        else:
            f = table.field_by_id(item.field or "")
            if f is None:
                raise QueryError({where: [f"{table.label} has no field '{item.field}'."]})
            if f.type == LogicalType.REFERENCE:
                raise QueryError({where: ["Count the related records, not their links."]})
            if item.agg in ("count", "count_distinct"):
                expr, agg_params = sub.value(sub.joins[()].alias, f)
                fn = "COUNT(DISTINCT" if item.agg == "count_distinct" else "COUNT("
                agg_sql = f"{fn} {expr})"
            else:
                allowed = NUMERIC if item.agg in ("sum", "avg") else ORDERED
                if f.type not in allowed:
                    kind = "numbers" if item.agg in ("sum", "avg") else "numbers or dates"
                    raise QueryError({where: [f"{item.agg} works on {kind}; {f.label} isn't one."]})
                expr, agg_params = sub.value(sub.joins[()].alias, f)
                agg_sql = f"{_AGG_SQL[item.agg]}({expr})"
        sql = f"(SELECT {agg_sql} {from_sql})"
        if item.agg in ("count", "count_distinct", "sum"):
            sql = f"COALESCE({sql}, 0)"
        return sql, [*agg_params, *from_params], f, table

    def related_condition(self, c: RelatedCondition, where: str) -> tuple[str, list[Any]]:
        if c.has in ("none", "any"):
            from_sql, params, _sub, _table = self.related_from(c.related, where)
            exists = f"EXISTS (SELECT 1 {from_sql})"
            return (f"NOT {exists}" if c.has == "none" else exists), params
        expr, params, f, _table = self.related_value(c, where)
        if f is not None and f.type in DATED and c.agg in ("min", "max"):
            value, rhs = self.clean(f, c.value, where), "%s::date"
            if f.type == LogicalType.DATETIME:
                rhs = "%s::timestamptz"
        else:
            try:
                value = str(Decimal(str(c.value).replace(",", "")))
            except (InvalidOperation, ValueError):
                raise QueryError({where: ["Compare with a number."]}) from None
            rhs = "%s::numeric"
        return f"{expr} {_SQL_OPS[c.has]} {rhs}", [*params, value]

    def related_column(self, m: RelatedMeasure, i: int, select, params, columns) -> None:
        where = f"related.{i}"
        key = f"r{i}"
        expr, ep, f, table = self.related_value(m, where)
        select.append(f'{expr} AS "{key}"')
        params += ep
        noun = table.label.lower()
        if f is None:
            label, column_type = f"Number of {noun}", "count"
        elif m.agg in ("count", "count_distinct"):
            label = f"{_AGG_WORDS.get(m.agg, 'Number of')} {f.label.lower()} ({noun})"
            if m.agg == "count":
                label = f"Number of {noun} with {f.label.lower()}"
            column_type = "count"
        else:
            if m.agg == "sum" and f.label.lower().startswith("total"):
                label = f"{f.label} ({noun})"  # "Total (sales)", not "Total total"
            else:
                label = f"{_AGG_WORDS[m.agg]} {f.label.lower()} ({noun})"
            column_type = "money" if f.currency else str(f.type.value)
        columns.append(
            Column(
                key=key,
                label=label,
                role="field",
                type=column_type,
                field_id=f.id if f else None,
                table_id=table.id,
                currency=f.currency if f else None,
                scale=f.scale if f else None,
                agg=m.agg,
                output=[key],
            )
        )

    # --- compile ----------------------------------------------------------------------------

    def compile(self, spec: QuerySpec) -> Compiled:
        base = self.ssd.table_by_id(spec.table)
        if base is None or (self.allowed is not None and base.id not in self.allowed):
            raise QueryError({"table": ["That table doesn't exist."]})
        self.joins[()] = _Join("t0", base)

        select: list[str] = []
        select_params: list[Any] = []
        columns: list[Column] = []
        group_positions: list[int] = []

        if spec.is_summary:
            for i, g in enumerate(spec.group_by):
                self.group(g, i, select, select_params, columns, group_positions)
            measure_sql: list[tuple[str, list[Any]]] = []
            for i, m in enumerate(spec.measures):
                before = len(select_params)
                self.measure(m, i, base, select, select_params, columns)
                measure_sql.append((select[-1].rsplit(" AS ", 1)[0], select_params[before:]))
            for i, c in enumerate(spec.calcs):
                self.calc(c, i, measure_sql, columns, select, select_params)
        else:
            refs = spec.select or [FieldRef(field=f.id) for f in base.fields[:DEFAULT_SELECT]]
            select.append('t0.id AS "id"')
            for i, ref in enumerate(refs):
                self.selected(ref, i, select, select_params, columns)
            for i, m in enumerate(spec.related):
                self.related_column(m, i, select, select_params, columns)

        where_sql, where_params = ("TRUE", [])
        if spec.where is not None:
            where_sql, where_params = self.where(spec.where, "where")

        order = []
        positions = {}
        for c in columns:
            positions[c.key] = c.output[0]
        for s in spec.order_by:
            if s.by not in positions:
                raise QueryError({"order_by": [f"Nothing to sort by called '{s.by}'."]})
            order.append(f'"{positions[s.by]}" {s.dir.upper()} NULLS LAST')
        if not spec.is_summary:
            order += ['"_created" DESC', '"id" DESC']
            select.append('t0.created_at AS "_created"')
        elif not order and group_positions:
            order = [f"{p} ASC NULLS LAST" for p in group_positions]

        # Only fixed SQL and output aliases are joined here; every value is a parameter.
        sql = (
            f"SELECT {', '.join(select)} FROM business_records t0 "  # noqa: S608
            + " ".join(self.join_sql)
            + " WHERE t0.workspace_id = %s AND t0.table_id = %s AND ("
            + where_sql
            + ")"
        )
        if group_positions:
            sql += " GROUP BY " + ", ".join(str(p) for p in group_positions)
        if order:
            sql += " ORDER BY " + ", ".join(order)
        # One extra row tells us the result was cut short.
        sql += " LIMIT %s"
        params = [
            *select_params,
            *self.join_params,
            self.workspace_id,
            base.id,
            *where_params,
            spec.limit + 1,
        ]
        return Compiled(sql=sql, params=params, columns=columns, limit=spec.limit)

    def group(self, g: GroupBy, i: int, select, params, columns, positions) -> None:
        where = f"group_by.{i}"
        join, f = self.resolve(g, where)
        key = f"g{i}"
        label = self.label(g, f)
        if f.type == LogicalType.REFERENCE:
            if g.bucket:
                raise QueryError({where: ["Only dates can be grouped by period."]})
            links, target = self.link_target(g, where)
            title = next((x for x in target.table.fields if x.display_role == "title"), None)
            select.append(f'{links}.to_record_id AS "{key}"')
            positions.append(len(select))
            if title is not None:
                select.append(f'MIN({target.alias}.data ->> %s) AS "{key}_title"')
                params.append(title.id)
            else:
                select.append(f'NULL AS "{key}_title"')
            columns.append(
                Column(
                    key=key,
                    label=label,
                    role="dimension",
                    type="reference",
                    field_id=f.id,
                    table_id=target.table.id,
                    output=[key, f"{key}_title"],
                )
            )
            return
        expr, ep = self.value(join.alias, f)
        column_type = "money" if f.currency else str(f.type.value)
        if g.bucket:
            if f.type not in DATED:
                raise QueryError({where: ["Only dates can be grouped by period."]})
            if f.type == LogicalType.DATETIME:
                expr, ep = f"({expr} AT TIME ZONE %s)", [*ep, str(self.tz)]
            expr, ep = f"date_trunc(%s, {expr})::date", [g.bucket, *ep]
            column_type = "period"
            label = f"{label} ({g.bucket})"
        select.append(f'{expr} AS "{key}"')
        params += ep
        positions.append(len(select))
        columns.append(
            Column(
                key=key,
                label=label,
                role="dimension",
                type=column_type,
                field_id=f.id,
                table_id=join.table.id,
                currency=f.currency,
                bucket=g.bucket,
                output=[key],
            )
        )

    def measure(self, m: Measure, i: int, base: Table, select, params, columns) -> None:
        where = f"measures.{i}"
        key = f"m{i}"
        if m.agg == "count" and m.field is None:
            select.append(f'COUNT(*) AS "{key}"')
            columns.append(
                Column(
                    key=key,
                    label=f"Number of {base.label.lower()}",
                    role="measure",
                    type="count",
                    table_id=base.id,
                    agg="count",
                    output=[key],
                )
            )
            return
        join, f = self.resolve(m, where)
        if f.type == LogicalType.REFERENCE:
            if m.agg not in ("count", "count_distinct"):
                raise QueryError({where: ["A link can only be counted."]})
            links, _target = self.link_target(FieldRef(field=f.id, via=m.via), where)
            fn = "COUNT(DISTINCT" if m.agg == "count_distinct" else "COUNT("
            select.append(f'{fn} {links}.to_record_id) AS "{key}"')
            column_type = "count"
        elif m.agg in ("count", "count_distinct"):
            expr, ep = self.value(join.alias, f)
            fn = "COUNT(DISTINCT" if m.agg == "count_distinct" else "COUNT("
            select.append(f'{fn} {expr}) AS "{key}"')
            params += ep
            column_type = "count"
        else:
            allowed = NUMERIC if m.agg in ("sum", "avg") else ORDERED
            if f.type not in allowed:
                kind = "numbers" if m.agg in ("sum", "avg") else "numbers or dates"
                raise QueryError({where: [f"{m.agg} works on {kind}; {f.label} isn't one."]})
            expr, ep = self.value(join.alias, f)
            select.append(f'{_AGG_SQL[m.agg]}({expr}) AS "{key}"')
            params += ep
            column_type = "money" if f.currency else str(f.type.value)
        label = self.label(m, f)
        if m.agg == "count":
            label = f"Number of {label.lower()}"
        elif m.agg == "sum" and label.lower().startswith("total"):
            pass  # "Total amount", not "Total total amount"
        else:
            label = f"{_AGG_WORDS[m.agg]} {label.lower()}"
        columns.append(
            Column(
                key=key,
                label=label,
                role="measure",
                type=column_type,
                field_id=f.id,
                table_id=join.table.id,
                currency=f.currency,
                scale=f.scale,
                agg=m.agg,
                output=[key],
            )
        )

    def calc(self, c: Calc, i: int, measure_sql, columns: list, select, params) -> None:
        """A worked-out measure: arithmetic over the measures' own SQL, so it groups and
        totals like them. Dividing by zero gives no value."""
        key = f"c{i}"
        sql, sql_params = self.calc_sql(c.expr, measure_sql)
        select.append(f'({sql}) AS "{key}"')
        params += sql_params
        measures = [col for col in columns if col.role == "measure" and col.key.startswith("m")]
        currency = next((m.currency for m in measures if m.currency), None)
        kind = {"money": "money", "percent": "percent"}.get(c.format, "decimal")
        columns.append(
            Column(
                key=key,
                label=c.label,
                role="measure",
                type=kind,
                currency=currency if kind == "money" else None,
                scale={"money": 2, "percent": 4}.get(kind, 2),
                agg="calc",
                output=[key],
            )
        )

    def calc_sql(self, expr: CalcExpr, measure_sql) -> tuple[str, list[Any]]:
        parts: list[str] = []
        params: list[Any] = []
        for term in (expr.left, expr.right):
            if isinstance(term, MeasureTerm):
                sql, p = measure_sql[term.measure]
                parts.append(f"(({sql})::numeric)")
                params += p
            elif isinstance(term, CalcExpr):
                sql, p = self.calc_sql(term, measure_sql)
                parts.append(f"({sql})")
                params += p
            else:
                parts.append("(%s::numeric)")
                params.append(Decimal(term.number))
        left, right = parts
        if expr.op == "/":
            return f"{left} / NULLIF({right}, 0)", params
        return f"{left} {expr.op} {right}", params

    def selected(self, ref: FieldRef, i: int, select, params, columns) -> None:
        where = f"select.{i}"
        join, f = self.resolve(ref, where)
        key = f"s{i}"
        if f.type == LogicalType.REFERENCE:
            links, target = self.link_target(ref, where)
            title = next((x for x in target.table.fields if x.display_role == "title"), None)
            select.append(f'{links}.to_record_id AS "{key}"')
            if title is not None:
                select.append(f'({target.alias}.data ->> %s) AS "{key}_title"')
                params.append(title.id)
            else:
                select.append(f'NULL AS "{key}_title"')
            output = [key, f"{key}_title"]
            column_type = "reference"
            table_id = target.table.id
        else:
            expr, ep = self.value(join.alias, f)
            select.append(f'{expr} AS "{key}"')
            params += ep
            output = [key]
            column_type = "money" if f.currency else str(f.type.value)
            table_id = join.table.id
        columns.append(
            Column(
                key=key,
                label=self.label(ref, f),
                role="field",
                type=column_type,
                field_id=f.id,
                table_id=table_id,
                currency=f.currency,
                scale=f.scale,
                output=output,
            )
        )

    def label(self, ref: FieldRef | Measure, f: FieldDef) -> str:
        """ "Customer area" for area via customer; just the label on the base table."""
        if not ref.via:
            return f.label
        last = self.joins[()].table
        names = []
        for step in ref.via:
            link = last.field_by_id(step)
            names.append(link.label if link else step)
            rel = self.schema.relationship_by_field.get(step)
            last = self.ssd.table_by_id(rel.to_table) if rel else last
        return " ".join([*names, f.label.lower()])


def _title_field(table: Table) -> FieldDef | None:
    return next((f for f in table.fields if f.display_role == "title"), None)


def period_range(name: str, today: date) -> tuple[date, date]:
    """[start, end) for a named period relative to ``today``. Weeks start on Monday."""
    one = timedelta(days=1)
    if name == "today":
        return today, today + one
    if name == "yesterday":
        return today - one, today
    if name.startswith("last_") and name.endswith("_days"):
        n = int(name[5:-5])
        return today - timedelta(days=n - 1), today + one
    week = today - timedelta(days=today.weekday())
    if name == "this_week":
        return week, week + timedelta(days=7)
    if name == "last_week":
        return week - timedelta(days=7), week
    month = today.replace(day=1)
    if name == "this_month":
        return month, _add_months(month, 1)
    if name == "last_month":
        return _add_months(month, -1), month
    quarter = today.replace(month=3 * ((today.month - 1) // 3) + 1, day=1)
    if name == "this_quarter":
        return quarter, _add_months(quarter, 3)
    if name == "last_quarter":
        return _add_months(quarter, -3), quarter
    year = today.replace(month=1, day=1)
    if name == "this_year":
        return year, year.replace(year=year.year + 1)
    if name == "last_year":
        return year.replace(year=year.year - 1), year
    raise ValueError(name)


def _add_months(d: date, n: int) -> date:
    months = d.year * 12 + d.month - 1 + n
    return d.replace(year=months // 12, month=months % 12 + 1, day=1)


def titles_readable(ssd: SSD, allowed: frozenset[str] | None) -> frozenset[str]:
    """Tables whose record names a member may see: their own, and those they link to."""
    if allowed is None:
        return frozenset(t.id for t in ssd.tables)
    linked = {r.to_table for r in ssd.relationships if r.from_table in allowed}
    return frozenset(allowed | linked)


def visible_ssd(ssd: SSD, allowed: frozenset[str] | None) -> SSD:
    """The structure limited to a member's tables (what Ask may describe to the model)."""
    if allowed is None:
        return ssd
    return ssd.model_copy(
        update={
            "tables": [t for t in ssd.tables if t.id in allowed],
            "relationships": [
                r for r in ssd.relationships if r.from_table in allowed and r.to_table in allowed
            ],
        }
    )


def compile_query(
    schema: ActiveSchema,
    spec: QuerySpec,
    *,
    workspace_id: Any,
    timezone: str,
    today: date,
    allowed_tables: frozenset[str] | None = None,
) -> Compiled:
    return _Compiler(schema, workspace_id, timezone, today, allowed_tables).compile(spec)
