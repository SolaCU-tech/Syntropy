"""Reconcile every worked-out value against the owner's file (ADR-34, phase 2).

The review used to compare row counts and typed-in money totals only, and skipped every
worked-out field. But the file almost always holds the same number: a line total, a balance,
a client's lifetime spend, the stock on hand. So before the owner sees the review, Syntropy
imports the records for real inside a savepoint, reads back every worked-out value exactly
as the workspace would show it (the same SQL as record pages, reports and Ask), compares each
with the file, and rolls the import back. Nothing is kept.

* A worked-out field read from a column is compared with that column, row by row.
* A balance with no column of its own (In stock, ADR-29) is compared with the file's own
  version of it: a worked-out column of the same table that moves with the same records (the
  file's "Stock on hand" = opening + deliveries - sales).
* A difference with one explanation that code can check on every row is settled by code and
  listed as an undoable assumption, not asked: a stock count taken *before* the sales and
  deliveries in the file (an opening stock) makes every row agree once those movements
  count.
* Anything else becomes one question per field, with examples, never a silent wrong figure.

Owners must be asked fewer questions, not more (ADR-34), so a field the review already asks
about (an AI rule the rows contradict) isn't asked twice.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction

from apps.schema_registry.ssd import SSD, FieldDef, LogicalType, Table
from apps.schema_registry.ssd import rules as rule_lang

from .mapping import ASSUMED, MUST, Item, MappingResult, show_money

logger = logging.getLogger("syntropy.reconcile")

EXAMPLES = 3


class _Rollback(Exception):
    pass


@dataclass
class Check:
    """One worked-out field compared with the file: (record key, file value) pairs."""

    table: Table
    field: FieldDef
    expected: dict[str, Any]  # record key -> the file's value
    against: FieldDef | None = None  # for a balance: the file column it is compared with


@dataclass
class Outcome:
    check: Check
    differ: list[tuple[str, Any, Any]] = field(default_factory=list)  # key, file, worked out

    @property
    def compared(self) -> int:
        return len(self.check.expected)


def reconcile_worked_out(job, ssd: SSD, result: MappingResult, decisions: dict) -> list[Item]:
    """Compare every worked-out value with the file; return the review items it raises and
    set ``result.counted_before`` for the stock counts it settled."""
    asked = {i["field_id"] for i in job.base_items or [] if i.get("kind") == "rule_mismatch"}
    checks = _checks(ssd, result, asked)
    if not checks:
        return []
    outcomes = _trial(job, result, checks, counted_before=set())
    if outcomes is None:
        return []
    items: list[Item] = []
    for outcome in outcomes:
        if not outcome.differ:
            continue
        f, table = outcome.check.field, outcome.check.table
        if f.balance is not None:
            fp = f"counted_before|{f.balance.start}"
            undone = (decisions.get(fp) or {}).get("choice") == "undo"
            if not undone and _explained_by_opening_count(job, result, outcome):
                result.counted_before.add(f.balance.start)
                items.append(_counted_before_item(table, outcome, fp))
                continue
        items.append(_question(table, outcome, result))
    return items


# --- What to compare ----------------------------------------------------------------------


def _checks(ssd: SSD, result: MappingResult, asked: set[str]) -> list[Check]:
    checks = []
    for table in ssd.tables:
        staged = result.tables.get(table.id)
        if staged is None or not staged.records:
            continue
        for f in table.fields:
            if f.id in asked or (f.rule is None and f.balance is None):
                continue
            column_of = f if f.balance is None else _file_twin(ssd, table, f)
            if column_of is None:
                continue
            # A record with an open question (an unreadable discount) is left out: its value
            # is asked about already, and the answer may change what it works out to.
            expected = {
                key: rec.values[column_of.id]
                for key, rec in staged.records.items()
                if rec.values.get(column_of.id) is not None and not rec.needs_check
            }
            if expected:
                checks.append(Check(table, f, expected, column_of if f.balance else None))
    return checks


def _file_twin(ssd: SSD, table: Table, balance_field: FieldDef) -> FieldDef | None:
    """The file's own version of a balance: a worked-out column of the same table that is
    moved by exactly the same links (stock on hand = opening + received - sold)."""
    balance = balance_field.balance
    moves = {m.via for m in [*balance.add, *balance.subtract]}
    if not moves:
        return None
    for f in table.fields:
        if f.id == balance_field.id or f.rule is None or f.rule.kind != "formula":
            continue
        if _movement_links(table, f, set()) == moves:
            return f
    return None


def _movement_links(table: Table, f: FieldDef, seen: set[str]) -> set[str]:
    if f.id in seen or f.rule is None:
        return set()
    seen.add(f.id)
    if f.rule.kind == "total":
        return {f.rule.via} if f.rule.via else set()
    links: set[str] = set()
    for ref in rule_lang.refs(f.rule.expr):
        if ref.via is not None:
            continue
        other = table.field_by_id(ref.field)
        if other is not None:
            links |= _movement_links(table, other, seen)
    return links


# --- The trial import ---------------------------------------------------------------------


def _trial(job, result: MappingResult, checks: list[Check], *, counted_before: set[str]):
    """Import for real in a savepoint, read the worked-out values back, roll back."""
    from apps.schema_registry.registry import RegistryError
    from apps.storage.errors import StorageError

    from .activation import record_id, write_records

    saved = result.counted_before
    result.counted_before = counted_before
    outcomes: list[Outcome] = []
    try:
        with transaction.atomic():
            store, _keys = write_records(job, job.workspace, result)
            for check in checks:
                outcome = Outcome(check)
                ids = {record_id(job, check.table.id, key): key for key in check.expected}
                rows = list(store.queryset(check.table.id).filter(id__in=list(ids)))
                for rec in store.hydrate(check.table.id, rows):
                    key = ids[rec.id]
                    want, got = check.expected[key], rec.values.get(check.field.id)
                    if not same(check.field, want, got):
                        outcome.differ.append((key, want, got))
                outcomes.append(outcome)
            raise _Rollback
    except _Rollback:
        return outcomes
    except (StorageError, RegistryError) as exc:
        # The records can't be imported yet (the review still has questions that stop
        # them): activation will say so. Nothing to compare until then.
        logger.info("Reconciliation skipped: %s", type(exc).__name__)
        return None
    finally:
        result.counted_before = saved


def same(f: FieldDef, want: Any, got: Any) -> bool:
    if want in (None, "") or got in (None, ""):
        return want in (None, "") and got in (None, "")
    if f.type in (LogicalType.INTEGER, LogicalType.DECIMAL):
        try:
            a, b = Decimal(str(want)), Decimal(str(got))
        except InvalidOperation:
            return False
        scale = f.scale if f.scale is not None else (0 if f.type == LogicalType.INTEGER else 4)
        return abs(a - b) <= Decimal(1).scaleb(-scale) / 2 + Decimal("1e-9")
    if f.type == LogicalType.DATE:
        return str(want)[:10] == str(got)[:10]
    return " ".join(str(want).split()).casefold() == " ".join(str(got).split()).casefold()


# --- Explanations and questions -----------------------------------------------------------


def _explained_by_opening_count(job, result: MappingResult, outcome: Outcome) -> bool:
    """Does every row agree once the stock count is read as taken before the file's
    movements (an opening stock)? Checked by importing again that way."""
    start = outcome.check.field.balance.start
    again = _trial(job, result, [outcome.check], counted_before={start})
    return bool(again) and not again[0].differ


def _counted_before_item(table: Table, outcome: Outcome, fp: str) -> Item:
    f, twin = outcome.check.field, outcome.check.against
    start = table.field_by_id(f.balance.start)
    start_label = start.label if start else "the stock count"
    message = (
        f"{start_label} in {table.label} is the stock before the records in your file, so "
        f"{f.label} counts them: it then matches your file's {twin.label} on all "
        f"{outcome.compared} {table.label.lower()}."
    )
    return Item(
        fingerprint=fp,
        kind="stock_counted_before",
        severity=ASSUMED,
        message=message,
        table_id=table.id,
        field_id=f.id,
        choices=["undo"],
        undoable=True,
        payload={"table": table.label, "field": f.label, "compared": outcome.compared},
    )


def _question(table: Table, outcome: Outcome, result: MappingResult) -> Item:
    f, check = outcome.check.field, outcome.check
    staged = result.tables[table.id].records
    title = next(
        (x for x in table.fields if x.display_role and x.display_role.value == "title"), None
    )

    def name(key: str) -> str:
        rec = staged.get(key)
        if rec is None:
            return key
        if title is not None and rec.values.get(title.id):
            return str(rec.values[title.id])
        return f"row {rec.source_rows[0]}" if rec.source_rows else key

    def shown(value: Any) -> str:
        if value in (None, ""):
            return "nothing"
        return show_money(value, f.currency) if f.currency else str(value)

    examples = "; ".join(
        f"{name(k)}: your file {shown(w)}, Syntropy {shown(g)}"
        for k, w, g in outcome.differ[:EXAMPLES]
    )
    against = f" with your file's {check.against.label}" if check.against else ""
    n, m = len(outcome.differ), outcome.compared
    message = (
        f"{f.label} worked out by Syntropy disagrees{against} on {n} of {m} "
        f"{table.label.lower()} (e.g. {examples})."
    )
    if f.balance is None:
        message += " Use Syntropy's rule, or keep your file's numbers as typed values?"
        choices = ["use_worked_out", "keep_typed"]
    else:
        choices = ["accept"]
    payload: dict[str, Any] = {
        "table": table.label,
        "field": f.label,
        "differ": n,
        "compared": m,
        "examples": [
            {"record": name(k), "file": w, "worked_out": g} for k, w, g in outcome.differ[:10]
        ],
    }
    if f.rule is not None:
        payload["rule"] = f.rule.model_dump(mode="json", exclude_none=True)
    return Item(
        fingerprint=f"worked_out_mismatch|{f.id}",
        kind="worked_out_mismatch",
        severity=MUST,
        message=message,
        group_key="totals",
        table_id=table.id,
        field_id=f.id,
        choices=choices,
        payload=payload,
    )
