"""Filled-in worked-out values (ADR-32 ``fill`` rules), worked out when a record is saved.

A filled-in value comes from this record and the records it links to: a unit price from
the product, a tier chosen by a condition. It is worked out when the record is created, and
again whenever something it reads changes on this record (the product picked, the
quantity), unless the person typed a value of their own. The value is then kept, so a later
price change never moves old records.

A typed value that differs from the worked-out one is a change by hand: owners and admins
may always make one; editors only within the workspace's limit for numbers (ADR-32 default
10%). Every change by hand is marked on the record ("Changed by hand") and in Activity.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from apps.schema_registry.ssd import FieldDef, LogicalType, Table
from apps.schema_registry.ssd import rules as rule_lang
from apps.tenancy.models import Membership, Role, Workspace

from .computed import present
from .models import BusinessRecord
from .values import _Invalid, canonicalize

NUMERIC = (LogicalType.INTEGER, LogicalType.DECIMAL)


@dataclass
class Change:
    """A filled-in value someone typed over."""

    field: FieldDef
    worked_out: Any
    entered: Any

    def reason(self) -> str:
        return (
            f"{self.field.label} changed by hand: worked out as {_show(self.worked_out)}, "
            f"entered {_show(self.entered)}"
        )


@dataclass
class FillResult:
    values: dict[str, Any] = field(default_factory=dict)  # field ID -> stored value
    changes: list[Change] = field(default_factory=list)
    errors: dict[str, list[str]] = field(default_factory=dict)


def fill_fields(table: Table) -> list[FieldDef]:
    """Filled-in values kept in the record's data (links are filled in by fill_links)."""
    return [
        f
        for f in table.fields
        if f.rule is not None and f.rule.kind == "fill" and f.type != LogicalType.REFERENCE
    ]


def link_fill_fields(table: Table) -> list[FieldDef]:
    """Links filled in from a linked record's own link (a repayment's customer, copied from
    the invoice it pays)."""
    return [
        f
        for f in table.fields
        if f.rule is not None and f.rule.kind == "fill" and f.type == LogicalType.REFERENCE
    ]


def linked_links(workspace: Workspace, ssd: Any, table: Table, links: dict[str, Any]) -> dict:
    """Every link-fill field of ``table`` worked out from this record's ``links`` (field ID
    -> record ID): the record each one's link points at, or None."""
    from .models import RecordRelationship

    rels = {r.from_field: r for r in ssd.relationships}
    out: dict[str, UUID | None] = {}
    for f in link_fill_fields(table):
        expr = f.rule.expr or {}  # type: ignore[union-attr]
        target = links.get(expr.get("via"))
        hop = rels.get(expr.get("field"))
        if not target or hop is None:
            out[f.id] = None
            continue
        out[f.id] = (
            RecordRelationship.objects.filter(
                workspace=workspace, from_record_id=target, relationship_id=hop.id
            )
            .values_list("to_record_id", flat=True)
            .first()
        )
    return out


def fill_links(
    workspace: Workspace,
    ssd: Any,
    table: Table,
    links: dict[str, Any],
    *,
    sent: set[str],
    changed: set[str] | None,
) -> dict[str, UUID]:
    """The links a save should fill in: on create, and again when the link it is copied
    through changed, unless the person picked one of their own."""
    out: dict[str, UUID] = {}
    for fid, value in linked_links(workspace, ssd, table, links).items():
        f = table.field_by_id(fid)
        via = (f.rule.expr or {}).get("via")  # type: ignore[union-attr]
        if value is None or (fid in sent and links.get(fid)):
            continue
        if changed is None or via in changed:
            out[fid] = value
    return out


def inputs(f: FieldDef) -> set[str]:
    """The fields of this record a fill rule reads (links count as their reference field)."""
    found: set[str] = set()
    for ref in rule_lang.refs(f.rule.expr):  # type: ignore[union-attr]
        found.add(ref.via or ref.field)
    return found


def work_out(
    workspace: Workspace,
    table: Table,
    current: dict[str, Any],
    *,
    linked_data: dict[UUID, dict[str, Any]] | None = None,
    ssd: Any = None,
) -> dict[str, Any]:
    """Every fill field of ``table`` worked out from ``current`` (field ID -> value; links
    as record IDs). Linked records are read from the database unless given; with ``ssd``,
    their live worked-out values (a product's cost worked out from its parts) are read too."""
    fills = fill_fields(table)
    if not fills:
        return {}
    wanted: set[UUID] = set()
    for f in fills:
        for ref in rule_lang.refs(f.rule.expr):  # type: ignore[union-attr]
            target = current.get(ref.via) if ref.via else None
            if target:
                wanted.add(UUID(str(target)))
    data = dict(linked_data or {})
    missing = wanted - set(data)
    if missing:
        rows = list(
            BusinessRecord.objects.filter(workspace=workspace, id__in=missing).values_list(
                "id", "table_id", "data"
            )
        )
        data.update({rid: dict(values) for rid, _t, values in rows})
        if ssd is not None:
            from .computed import computed_values

            by_table: dict[str, list[UUID]] = {}
            for rid, tid, _values in rows:
                by_table.setdefault(tid, []).append(rid)
            for tid, ids in by_table.items():
                linked_table = ssd.table_by_id(tid)
                if linked_table is None or not any(f.computed for f in linked_table.fields):
                    continue
                for rid, values in computed_values(ssd, workspace.pk, linked_table, ids).items():
                    data[rid].update({k: v for k, v in values.items() if v is not None})
    values = dict(current)
    result: dict[str, Any] = {}
    # A fill may read another fill on the same record; two passes settle any order.
    for _ in range(2):
        for f in fills:

            def lookup(ref: rule_lang.Ref) -> Any:
                if ref.via is None:
                    return values.get(ref.field)
                target = values.get(ref.via)
                if not target:
                    return None
                return data.get(UUID(str(target)), {}).get(ref.field)

            value = _stored(f, rule_lang.evaluate(f.rule.expr, lookup))  # type: ignore[union-attr,arg-type]
            result[f.id] = value
            values[f.id] = value
    return result


def _stored(f: FieldDef, value: Any) -> Any:
    shown = present(f, value)
    if shown is None:
        return None
    try:
        return canonicalize(f, shown)
    except _Invalid:
        return None


def apply(
    workspace: Workspace,
    table: Table,
    current: dict[str, Any],
    *,
    sent: set[str],
    changed: set[str] | None,
    actor=None,
    ssd: Any = None,
) -> FillResult:
    """Fill in the values a save should get.

    ``current`` is the record as it will be (scalars and links), ``sent`` the fields the
    person sent, and ``changed`` the fields that changed (None when creating). A fill field
    the person didn't send is filled in on create, and again when something it reads
    changed; one they sent is kept, and checked as a change by hand.
    """
    result = FillResult()
    fills = fill_fields(table)
    if not fills:
        return result
    worked = work_out(workspace, table, current, ssd=ssd)
    limit: Decimal | None = None
    for f in fills:
        value = worked.get(f.id)
        if f.id not in sent or current.get(f.id) is None:
            if (changed is None or inputs(f) & changed) and value is not None:
                result.values[f.id] = value
            continue
        entered = current.get(f.id)
        if value is None or entered is None or _same(f, value, entered):
            continue
        if limit is None:
            limit = _limit(workspace, actor)
        if f.type in NUMERIC and limit >= 0 and not _within(value, entered, limit):
            result.errors.setdefault(f.id, []).append(
                f"You can change this by up to {limit:,.0f}% from the worked-out "
                f"{_show(value)}. Ask an owner or admin for a bigger change."
            )
            continue
        result.changes.append(Change(f, value, entered))
    return result


def _limit(workspace: Workspace, actor) -> Decimal:
    """The editor's limit in percent, or -1 for no limit (owners, admins, the system)."""
    if actor is None:
        return Decimal(-1)
    role = (
        Membership.objects.filter(workspace=workspace, user=actor)
        .values_list("role", flat=True)
        .first()
    )
    if role in (Role.OWNER, Role.ADMIN):
        return Decimal(-1)
    return Decimal(workspace.worked_out_change_limit)


def _within(worked: Any, entered: Any, limit: Decimal) -> bool:
    a, b = Decimal(str(worked)), Decimal(str(entered))
    if a == 0:
        return b == 0
    return abs(b - a) / abs(a) * 100 <= limit


def _same(f: FieldDef, a: Any, b: Any) -> bool:
    if f.type in NUMERIC:
        return Decimal(str(a)) == Decimal(str(b))
    return str(a) == str(b)


def _show(value: Any) -> str:
    if isinstance(value, str):
        try:
            d = Decimal(value)
        except ArithmeticError:
            return value
        return f"{d:,}"
    if isinstance(value, int | Decimal):
        return f"{value:,}"
    return str(value)


def preview(workspace: Workspace, ssd: Any, table: Table, raw: dict[str, Any]) -> dict[str, Any]:
    """What a form should show for a record being typed in: filled-in values and row formulas
    worked out from what has been typed so far. Values that don't read yet are left out.
    Totals across other records need the record saved first, so they are not previewed."""
    from .computed import computed_values

    current: dict[str, Any] = {}
    for f in table.fields:
        if f.id not in raw or raw[f.id] in (None, "") or f.computed:
            continue
        try:
            value = canonicalize(f, raw[f.id])
        except _Invalid:
            continue
        current[f.id] = str(value) if f.type == LogicalType.REFERENCE else value
    shown: dict[str, Any] = {}
    for fid, target in linked_links(workspace, ssd, table, current).items():
        if target is not None and fid not in current:
            shown[fid] = str(target)
    for fid, value in work_out(workspace, table, current, ssd=ssd).items():
        if fid not in current:
            current[fid] = value
        shown[fid] = present(table.field_by_id(fid), value)  # type: ignore[arg-type]

    rels = {r.from_field: r for r in ssd.relationships}
    linked: dict[str, dict[str, Any]] = {}
    for f in table.fields:
        if f.type != LogicalType.REFERENCE or not current.get(f.id):
            continue
        target_table = ssd.table_by_id(rels[f.id].to_table)
        row = BusinessRecord.objects.filter(workspace=workspace, id=current[f.id]).first()
        if row is None or target_table is None:
            continue
        values = dict(row.data)
        values.update(computed_values(ssd, workspace.pk, target_table, [row.id]).get(row.id, {}))
        linked[f.id] = values

    def lookup(ref: rule_lang.Ref) -> Any:
        if ref.via is None:
            return current.get(ref.field)
        return linked.get(ref.via, {}).get(ref.field)

    formulas = [f for f in table.fields if f.rule is not None and f.rule.kind == "formula"]
    for _ in range(2):
        for f in formulas:
            own = [table.field_by_id(r.field) for r in rule_lang.refs(f.rule.expr) if r.via is None]  # type: ignore[union-attr]
            if any(o is not None and o.computed and o.id not in shown for o in own):
                continue
            value = present(f, rule_lang.evaluate(f.rule.expr, lookup))  # type: ignore[union-attr,arg-type]
            shown[f.id] = value
            current[f.id] = value
    return shown
