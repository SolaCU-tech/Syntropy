"""Worked-out fields such as stock on hand (ADR-29, spec section 8).

A worked-out field is never stored. Its value is computed in SQL whenever it is read:

    starting number (e.g. the last stock count)
    + every "add" movement (e.g. quantity received)
    - every "subtract" movement (e.g. quantity sold)

counting only movement records created after the starting number was last set (its
``balance_anchors`` row, or the record's creation if it has none). Because it is computed
from the records themselves, it can't drift: deleting a sale puts the stock back, editing a
sale's quantity changes it, and a new stock count starts again from the counted number.

The same SQL expression serves record pages, table filters and sorting, the query engine
(reports, Ask, KPIs and insights), so every screen agrees.
"""

from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import connection
from django.db.models import DecimalField
from django.db.models.expressions import RawSQL
from django.utils import timezone

from apps.schema_registry.ssd import SSD, FieldDef, LogicalType, Table

from .models import BalanceAnchor

_MOVEMENT = (
    "COALESCE((SELECT SUM((m.data ->> %s)::numeric) "
    "FROM record_relationships r JOIN business_records m "
    "ON m.workspace_id = r.workspace_id AND m.id = r.from_record_id "
    "WHERE r.workspace_id = {a}.workspace_id AND {target} "
    "AND r.relationship_id = %s {where}"
    "AND m.created_at > COALESCE((SELECT b.set_at FROM balance_anchors b "
    "WHERE b.workspace_id = {a}.workspace_id AND b.record_id = {a}.id AND b.field_id = %s), "
    "{a}.created_at)), 0)"
)
# A movement that reaches this record through a record in between (ADR-32).
_THROUGH = (
    "r.to_record_id IN (SELECT h.from_record_id FROM record_relationships h "
    "WHERE h.workspace_id = {a}.workspace_id AND h.to_record_id = {a}.id "
    "AND h.relationship_id = %s)"
)


def is_balance(field: FieldDef) -> bool:
    return field.balance is not None


def balance_sql(ssd: SSD, alias: str, field: FieldDef) -> tuple[str, list[Any]]:
    """A numeric SQL expression for ``field`` on the record row aliased ``alias``.

    ``alias`` comes from trusted code (never a request); every ID is a bound parameter.
    The value is NULL when the row itself is missing (an empty LEFT JOIN).
    """
    balance = field.balance
    if balance is None:
        raise ValueError(f"{field.id} is not a worked-out field")
    rels = {r.from_field: r for r in ssd.relationships}
    parts = [f"COALESCE(({alias}.data ->> %s)::numeric, 0)"]
    params: list[Any] = [balance.start]
    for sign, moves in (("+", balance.add), ("-", balance.subtract)):
        for move in moves:
            target, tparams = f"r.to_record_id = {alias}.id", []
            if move.then is not None:
                target, tparams = _THROUGH.format(a=alias), [rels[move.then].id]
            where, wparams = "", []
            if move.where is not None:
                from .computed import movement_condition

                source = ssd.table_by_id(rels[move.via].from_table)
                cond, wparams = movement_condition(ssd, "m", source, move.where)
                where = f"AND ({cond}) "
            sql = _MOVEMENT.format(a=alias, target=target, where=where)
            parts.append(f"{sign} " + sql)
            params += [move.amount, *tparams, rels[move.via].id, *wparams, balance.start]
    return f"(CASE WHEN {alias}.id IS NULL THEN NULL ELSE {' '.join(parts)} END)", params


def balance_expression(ssd: SSD, field: FieldDef) -> RawSQL:
    """The same expression for a Django queryset over ``business_records``."""
    sql, params = balance_sql(ssd, "business_records", field)
    return RawSQL(sql, params, output_field=DecimalField())  # noqa: S611 - IDs are parameters


def present(field: FieldDef, value: Decimal | None) -> int | str | None:
    """A computed value in the field's stored form (integers as int, decimals as strings)."""
    if value is None:
        return None
    if field.type == LogicalType.INTEGER and value == value.to_integral_value():
        return int(value)
    if field.type == LogicalType.DECIMAL and field.scale is not None:
        return str(value.quantize(Decimal(1).scaleb(-field.scale)))
    return str(value.normalize())


def balance_values(
    ssd: SSD, workspace_id: Any, table: Table, record_ids: Sequence[UUID]
) -> dict[UUID, dict[str, Any]]:
    """Every worked-out field of ``table`` for the given records, in one query."""
    fields = [f for f in table.fields if is_balance(f)]
    if not fields or not record_ids:
        return {}
    select, params = [], []
    for f in fields:
        sql, p = balance_sql(ssd, "t0", f)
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


def start_fields(table: Table) -> set[str]:
    """Fields of ``table`` that some worked-out field starts from (stock counts)."""
    return {f.balance.start for f in table.fields if f.balance is not None}


def set_anchors(
    workspace: Any, field_ids: Iterable[str], record_ids: Iterable[UUID], *, at=None
) -> None:
    """Mark these starting numbers as set now (or ``at``): only later movements count."""
    now = at or timezone.now()
    rows = [
        BalanceAnchor(workspace=workspace, record_id=rid, field_id=fid, set_at=now)
        for rid in record_ids
        for fid in field_ids
    ]
    if rows:
        BalanceAnchor.objects.bulk_create(
            rows,
            batch_size=1000,
            update_conflicts=True,
            unique_fields=["workspace", "record_id", "field_id"],
            update_fields=["set_at"],
        )
