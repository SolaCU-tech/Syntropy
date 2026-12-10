"""Live worked-out fields as SQL (ADR-29 balances and ADR-32 formulas and totals).

A live worked-out field is never stored. Whenever it is read, the same SQL expression works
it out from the records themselves, so it can't drift: editing a sale's quantity changes the
product's units sold, deleting a visit takes it off the patient's balance, and every screen
(record pages, table filters and sorting, reports, Ask, KPIs and insights) agrees.

Rules are the JSON expressions described in ``apps.schema_registry.ssd.rules``. Aliases come
from trusted code; every ID and constant is a bound parameter.
"""

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from django.db import connection
from django.db.models import DecimalField, TextField
from django.db.models.expressions import RawSQL

from apps.schema_registry.ssd import SSD, FieldDef, LogicalType, Table
from apps.schema_registry.ssd import rules as rule_lang

from . import balances

NUMERIC = (LogicalType.INTEGER, LogicalType.DECIMAL)
MAX_NESTING = 6


class _Compiler:
    def __init__(self, ssd: SSD):
        self.ssd = ssd
        self.rels = {r.from_field: r for r in ssd.relationships}
        self.owner = {f.id: t for t in ssd.tables for f in t.fields}
        self.counter = 0

    def alias(self) -> str:
        self.counter += 1
        return f"cw{self.counter}"

    def field(self, alias: str, field: FieldDef, depth: int) -> tuple[str, list[Any]]:
        """Any field's value on the row ``alias``: numeric for numbers, text otherwise."""
        if depth > MAX_NESTING:
            raise ValueError("worked-out fields nest too deeply")
        if field.balance is not None:
            return balances.balance_sql(self.ssd, alias, field)
        if field.rule is not None and field.rule.live:
            return self.rule(alias, field, depth + 1)
        if field.type in NUMERIC:
            return f"(({alias}.data ->> %s)::numeric)", [field.id]
        return f"({alias}.data ->> %s)", [field.id]

    def rule(self, alias: str, field: FieldDef, depth: int) -> tuple[str, list[Any]]:
        rule = field.rule
        if rule is None:  # pragma: no cover - callers check
            raise ValueError("not a rule field")
        table = self.owner[field.id]
        if rule.kind == "formula":
            sql, params = self.expr(alias, table, rule.expr or {}, depth)
        else:
            rel = self.rels[rule.via]
            source = self.ssd.table_by_id(rel.from_table)
            m = self.alias()
            r = self.alias()
            order = ""
            if rule.agg == "count":
                value, params = "COUNT(*)", []
            elif rule.agg == "latest":
                value, params = self.expr(m, source, rule.of or {}, depth)
                # The latest linked record: by its date when the rule names one, then by when
                # it was added.
                if rule.order_by is not None:
                    by = source.field_by_id(rule.order_by)
                    key = "::numeric" if by is not None and by.type in NUMERIC else ""
                    order = f" ORDER BY ({m}.data ->> %s){key} DESC NULLS LAST,"
                order = (order or " ORDER BY") + f" {m}.created_at DESC, {m}.id DESC LIMIT 1"
            else:
                inner, params = self.expr(m, source, rule.of or {}, depth)
                value = f"{rule.agg.upper()}({inner})"  # type: ignore[union-attr]
            where, wp = ("TRUE", [])
            if rule.where is not None:
                where, wp = self.cond(m, source, rule.where, depth)
            target, tp = f"{r}.to_record_id = {alias}.id", []
            if rule.then is not None:
                h = self.alias()
                target = (
                    f"{r}.to_record_id IN (SELECT {h}.from_record_id "  # noqa: S608
                    f"FROM record_relationships {h} "
                    f"WHERE {h}.workspace_id = {alias}.workspace_id "
                    f"AND {h}.to_record_id = {alias}.id AND {h}.relationship_id = %s)"
                )
                tp = [self.rels[rule.then].id]
            sub = (
                f"(SELECT {value} FROM record_relationships {r} JOIN business_records {m} "  # noqa: S608
                f"ON {m}.workspace_id = {r}.workspace_id AND {m}.id = {r}.from_record_id "
                f"WHERE {r}.workspace_id = {alias}.workspace_id AND {target} "
                f"AND {r}.relationship_id = %s AND ({where}){order})"
            )
            params = [*params, *tp, rel.id, *wp, *([rule.order_by] if "->>" in order else [])]
            sql = f"COALESCE({sub}, 0)" if rule.agg in ("sum", "count") else sub
        if field.type in NUMERIC:
            sql = f"({sql})::numeric"
        return f"(CASE WHEN {alias}.id IS NULL THEN NULL ELSE {sql} END)", params

    def ref(self, alias: str, table: Table, ref: rule_lang.Ref, depth: int):
        if ref.via is None:
            target = table.field_by_id(ref.field)
            return (*self.field(alias, target, depth), target)  # type: ignore[arg-type]
        rel = self.rels[ref.via]
        linked = self.ssd.table_by_id(rel.to_table)
        target = linked.field_by_id(ref.field)  # type: ignore[union-attr]
        r, lk = self.alias(), self.alias()
        inner, params = self.field(lk, target, depth)  # type: ignore[arg-type]
        sql = (
            f"(SELECT {inner} FROM record_relationships {r} JOIN business_records {lk} "  # noqa: S608
            f"ON {lk}.workspace_id = {r}.workspace_id AND {lk}.id = {r}.to_record_id "
            f"WHERE {r}.workspace_id = {alias}.workspace_id AND {r}.from_record_id = {alias}.id "
            f"AND {r}.relationship_id = %s LIMIT 1)"
        )
        return sql, [*params, rel.id], target

    def numeric(self, table: Table, expr: dict) -> bool:
        def is_num(ref: rule_lang.Ref) -> bool:
            if ref.via is None:
                return table.field_by_id(ref.field).type in NUMERIC  # type: ignore[union-attr]
            target = self.ssd.table_by_id(self.rels[ref.via].to_table)
            return target.field_by_id(ref.field).type in NUMERIC  # type: ignore[union-attr]

        return rule_lang.is_numeric(expr, is_num)

    def expr(self, alias: str, table: Table, expr: dict, depth: int) -> tuple[str, list[Any]]:
        if "number" in expr:
            return "(%s::numeric)", [expr["number"]]
        if "text" in expr:
            return "(%s::text)", [expr["text"]]
        if "field" in expr:
            sql, params, _target = self.ref(
                alias, table, rule_lang.Ref(expr["field"], expr.get("via")), depth
            )
            return sql, params
        if "op" in expr:
            op = expr["op"]
            parts, params = [], []
            for arg in expr["args"]:
                sql, p = self.expr(alias, table, arg, depth)
                parts.append(sql)
                params += p
            if op == "round":
                return f"ROUND({parts[0]}, {int(expr['places'])})", params
            zeroed = [f"COALESCE({p}, 0)" for p in parts]
            if op in ("min", "max"):
                fn = "LEAST" if op == "min" else "GREATEST"
                return f"{fn}({', '.join(zeroed)})", params
            if op == "/":
                sql = zeroed[0]
                for p in zeroed[1:]:
                    sql = f"({sql} / NULLIF({p}, 0))"
                return sql, params
            return "(" + f" {op} ".join(zeroed) + ")", params
        cases, params = [], []
        for case in expr["if"]:
            cond, cp = self.cond(alias, table, case["when"], depth)
            then, tp = self.expr(alias, table, case["then"], depth)
            cases.append(f"WHEN {cond} THEN {then}")
            params += cp + tp
        other, op_ = self.expr(alias, table, expr["else"], depth)
        return f"(CASE {' '.join(cases)} ELSE {other} END)", params + op_

    def cond(self, alias: str, table: Table, cond: dict, depth: int) -> tuple[str, list[Any]]:
        for key, joiner in (("all", " AND "), ("any", " OR ")):
            if key in cond:
                parts, params = [], []
                for part in cond[key]:
                    sql, p = self.cond(alias, table, part, depth)
                    parts.append(f"({sql})")
                    params += p
                return joiner.join(parts), params
        if "not" in cond:
            sql, params = self.cond(alias, table, cond["not"], depth)
            return f"NOT COALESCE(({sql}), FALSE)", params
        left, params = self.expr(alias, table, cond["left"], depth)
        kind = cond["is"]
        if kind in ("blank", "not_blank"):
            sql = f"({left} IS NULL OR ({left})::text = '')"
            return (sql if kind == "blank" else f"NOT {sql}"), params + params
        if kind in rule_lang.MEMBERSHIP:
            values = [v.strip().lower() for v in cond["values"]]
            marks = ", ".join(["%s"] * len(values))
            text = f"lower(trim(({left})::text))"
            if kind == "in":
                return f"({text} IN ({marks}))", params + values
            return f"({left} IS NULL OR {text} NOT IN ({marks}))", params + params + values
        right, rp = self.expr(alias, table, cond["right"], depth)
        op = {"eq": "=", "ne": "IS DISTINCT FROM", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[
            kind
        ]
        if self.numeric(table, cond["left"]) and self.numeric(table, cond["right"]):
            return f"({left} {op} {right})", params + rp
        return f"(lower(({left})::text) {op} lower(({right})::text))", params + rp


def computed_sql(ssd: SSD, alias: str, field: FieldDef) -> tuple[str, list[Any]]:
    """The SQL for a live worked-out field on the row aliased ``alias``."""
    return _Compiler(ssd).field(alias, field, 0)


def computed_expression(ssd: SSD, field: FieldDef) -> RawSQL:
    """The same expression for a Django queryset over ``business_records``."""
    sql, params = computed_sql(ssd, "business_records", field)
    output = DecimalField() if field.type in NUMERIC else TextField()
    return RawSQL(sql, params, output_field=output)  # noqa: S611 - IDs are parameters


def present(field: FieldDef, value: Any) -> Any:
    """A worked-out value in the field's stored form (integers as int, decimals as strings)."""
    if value is None:
        return None
    if field.type in NUMERIC:
        if not isinstance(value, Decimal):
            try:
                value = Decimal(str(value))
            except ArithmeticError:
                return None
        if field.type == LogicalType.INTEGER:
            return int(value.to_integral_value(ROUND_HALF_UP))
        if field.scale is not None:
            return str(value.quantize(Decimal(1).scaleb(-field.scale), ROUND_HALF_UP))
        return str(value.normalize())
    if field.type == LogicalType.ENUM:
        keys = {o.key for o in field.options or []}
        text = str(value)
        return text if text in keys else None
    return str(value)


def computed_values(
    ssd: SSD, workspace_id: Any, table: Table, record_ids: Sequence[UUID]
) -> dict[UUID, dict[str, Any]]:
    """Every live worked-out field of ``table`` for the given records, in one query."""
    fields = [f for f in table.fields if f.computed]
    if not fields or not record_ids:
        return {}
    compiler = _Compiler(ssd)
    select, params = [], []
    for f in fields:
        sql, p = compiler.field("t0", f, 0)
        select.append(sql)
        params += p
    query = (
        f"SELECT t0.id, {', '.join(select)} FROM business_records t0 "  # noqa: S608
        "WHERE t0.workspace_id = %s AND t0.table_id = %s AND t0.id = ANY(%s::uuid[])"
    )
    with connection.cursor() as cursor:
        cursor.execute(query, [*params, workspace_id, table.id, [str(i) for i in record_ids]])
        rows = cursor.fetchall()
    return {row[0]: {f.id: present(f, row[i + 1]) for i, f in enumerate(fields)} for row in rows}


def movement_condition(ssd: SSD, alias: str, table: Table, cond: dict) -> tuple[str, list[Any]]:
    """A balance movement's condition (ADR-29 with ADR-32 filters) on the row ``alias``."""
    return _Compiler(ssd).cond(alias, table, cond, 0)
