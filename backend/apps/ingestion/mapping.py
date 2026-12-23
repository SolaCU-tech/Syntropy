"""Mapping and reconciliation: from source rows to staged records (spec section 7, step 6).

A pure, deterministic function of the draft SSD, the read plan, the parsed sheets and the
owner's decisions so far. It is re-run after every decision or structure edit, so the review
screen always shows the consequences, and Phase 5's import runs exactly the same code.

Every uncertainty becomes a review item with a stable *fingerprint* (made of IDs, source
positions and values, never of database row IDs), so a decision survives re-runs. Items are
"must decide" when they change a value's meaning, merge records, or leave the numbers not
reconciling; lower-risk choices are "assumed" and listed with Undo where undo is possible
(ADR-17).
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from apps.schema_registry.ssd import SSD, FieldDef, LogicalType, Table

from . import cells
from .cells import Certainty, DateOrder
from .counts import count_of
from .entities import duplicate_groups
from .profiling import DataRow, SheetData

MUST = "must_decide"
ASSUMED = "assumed"
MAX_ITEMS_PER_GROUP = 500  # beyond this, one summary item stands in for the rest

SheetKey = tuple[str, str]


@dataclass
class Item:
    fingerprint: str
    kind: str
    severity: str
    message: str
    group_key: str = ""
    table_id: str | None = None
    field_id: str | None = None
    source_file: str | None = None
    source_sheet: str | None = None
    source_row: int | None = None
    choices: list[str] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)
    undoable: bool = False
    # True when the owner's decision on this item has been applied in this run.
    settled: bool = False


@dataclass
class StagedRecord:
    key: str  # stable within a run: "row:<file>:<sheet>:<row>" or "name:<normalized title>"
    values: dict[str, Any] = field(default_factory=dict)  # field ID -> canonical value
    links: dict[str, str] = field(default_factory=dict)  # field ID -> target record key
    source_rows: list[int] = field(default_factory=list)
    needs_check: bool = False
    # Why it needs a check, in the owner's words: the messages of the unsettled items.
    check_reasons: list[str] = field(default_factory=list)


@dataclass
class TableResult:
    table_id: str
    records: dict[str, StagedRecord] = field(default_factory=dict)
    rows_read: int = 0
    rows_skipped: int = 0


@dataclass
class MappingResult:
    tables: dict[str, TableResult]
    items: list[Item]
    reconciliation: list[dict[str, Any]]
    # Stock counts taken before the movements imported with them (ADR-34, see
    # ``reconcile``): those movements count towards the balance.
    counted_before: set[str] = field(default_factory=set)

    @property
    def rows_read(self) -> int:
        return sum(t.rows_read for t in self.tables.values())

    @property
    def rows_matched(self) -> int:
        return sum(
            sum(1 for r in t.records.values() if not r.needs_check)
            for t in self.tables.values()
            if t.rows_read
        )

    def counts(self) -> dict[str, int]:
        return {tid: len(t.records) for tid, t in self.tables.items()}


def money_text(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


_SYMBOLS = {"NGN": "\u20a6", "USD": "$", "GBP": "\u00a3", "EUR": "\u20ac"}


def show_money(value: Decimal | str, currency: str | None) -> str:
    """For messages: "\u20a61,200.00". The UI formats numbers itself from the raw strings."""
    d = Decimal(value)
    sign = "-" if d < 0 else ""
    symbol = _SYMBOLS.get(currency or "", f"{currency} " if currency else "")
    return f"{sign}{symbol}{abs(d):,.2f}"


def link_key_fields(table: Table) -> list[FieldDef]:
    """The fields a link from another table can name a record by: its title first, then its
    unique identifiers (any kind of business: codes, tags, numbers, emails)."""
    title = [f for f in table.fields if f.display_role == "title"]
    unique = [
        f
        for f in table.fields
        if f.unique
        and f.display_role != "title"
        and f.type in (LogicalType.TEXT, LogicalType.INTEGER)
    ]
    return title + unique


class _Mapper:
    def __init__(
        self,
        ssd: SSD,
        plan: dict[str, dict[str, Any]],
        sheets: dict[SheetKey, SheetData],
        decisions: dict[str, dict[str, Any]],
        known: dict[str, dict[str, str]] | None = None,
    ):
        self.ssd = ssd
        self.plan = plan
        self.sheets = sheets
        self.decisions = decisions
        self.items: dict[str, Item] = {}
        self.group_counts: dict[str, int] = defaultdict(int)
        self.reconciliation: list[dict[str, Any]] = []
        self.results: dict[str, TableResult] = {t.id: TableResult(t.id) for t in ssd.tables}
        self.mappings: dict[str, list] = defaultdict(list)
        for m in ssd.source_mappings:
            self.mappings[m.table].append(m)
        self.links = {r.from_field: r for r in ssd.relationships}
        self.date_orders: dict[str, DateOrder] = {}
        # Per distinct table: normalized title -> canonical record key after merges.
        self.aliases: dict[str, dict[str, str]] = defaultdict(dict)
        # Records already in the workspace that links can match, as "existing:<id>" keys
        # (imports after activation).
        for table_id, names in (known or {}).items():
            self.aliases[table_id].update(names)

    # --- helpers --------------------------------------------------------------------------

    def add(self, item: Item, *, settled: bool | None = None) -> None:
        """Record an item. ``settled`` says whether a decision on it has been applied; by
        default, any recorded decision counts."""
        item.settled = (item.fingerprint in self.decisions) if settled is None else settled
        if item.fingerprint in self.items:
            return
        group = f"{item.kind}:{item.group_key}"
        self.group_counts[group] += 1
        if self.group_counts[group] > MAX_ITEMS_PER_GROUP:
            return
        self.items[item.fingerprint] = item

    def decision(self, fingerprint: str) -> dict[str, Any] | None:
        return self.decisions.get(fingerprint)

    def sheet_for(self, table: Table) -> tuple[SheetKey | None, SheetData | None]:
        p = self.plan.get(table.id) or {}
        key = (p.get("source_file"), p.get("source_sheet"))
        if key[0] is None:
            return None, None
        return key, self.sheets.get(key)

    def rows_of(self, key: SheetKey, sheet: SheetData) -> list[DataRow]:
        rows = list(sheet.rows)
        # Rows the design set aside as not records (checked against the file when it was
        # built): shown under "What we assumed", and back in with one undo.
        skip = {}
        for p in self.plan.values():
            if (p.get("source_file"), p.get("source_sheet")) == key:
                skip.update(p.get("skip_rows") or {})
        for row in [r for r in rows if str(r.number) in skip]:
            fp = f"skipped_row|{key[0]}|{key[1]}|{row.number}"
            if (self.decision(fp) or {}).get("choice") == "undo":
                continue
            rows.remove(row)
            self.add(
                Item(
                    fingerprint=fp,
                    kind="skipped_row",
                    severity=ASSUMED,
                    message=f"Row {row.number} of {key[1]} isn't a record "
                    f"({skip[str(row.number)]}), so we didn't import it.",
                    group_key=f"{key[0]}|{key[1]}",
                    source_file=key[0],
                    source_sheet=key[1],
                    source_row=row.number,
                    choices=["undo"],
                    undoable=True,
                    payload={"cells": row.cells[:12]},
                )
            )
        for row in sheet.totals_rows:
            fp = f"totals_row|{key[0]}|{key[1]}|{row.number}"
            undone = (self.decision(fp) or {}).get("choice") == "undo"
            self.add(
                Item(
                    fingerprint=fp,
                    kind="totals_row",
                    severity=ASSUMED,
                    message=f"Row {row.number} of {key[1]} looks like a totals row, so we "
                    "used it to check the numbers instead of importing it.",
                    group_key=f"{key[0]}|{key[1]}",
                    source_file=key[0],
                    source_sheet=key[1],
                    source_row=row.number,
                    choices=["undo"],
                    undoable=True,
                    payload={"cells": row.cells[:12]},
                )
            )
            if undone:
                rows.append(row)
        rows.sort(key=lambda r: r.number)
        return rows

    # --- dates ----------------------------------------------------------------------------

    def date_order(self, table: Table, f: FieldDef, key: SheetKey, sheet: SheetData, idx: int):
        if f.id in self.date_orders:
            return self.date_orders[f.id]
        fp = f"ambiguous_date|{f.id}"
        decided = (self.decision(fp) or {}).get("choice")
        convention = cells.detect_date_convention(sheet.column(idx))
        if convention.ambiguous or convention.conflicting:
            examples = list(convention.examples)
            first = examples[0] if examples else ""
            d1, d2, _ = cells.date_readings(first)
            if convention.conflicting:
                message = (
                    f"Some dates in '{sheet.headers[idx]}' only make sense day-first and "
                    "others only month-first. Which does this column use?"
                )
            else:
                message = (
                    f"Does {first} in '{sheet.headers[idx]}' mean "
                    f"{d1.day} {d1:%B %Y} or {d2.day} {d2:%B %Y}?"
                    if d1 and d2
                    else f"Which date order does '{sheet.headers[idx]}' use?"
                )
            self.add(
                Item(
                    fingerprint=fp,
                    kind="ambiguous_date",
                    severity=MUST,
                    message=message,
                    group_key=f.id,
                    table_id=table.id,
                    field_id=f.id,
                    source_file=key[0],
                    source_sheet=key[1],
                    choices=["day_first", "month_first"],
                    payload={
                        "column": sheet.headers[idx],
                        "examples": examples,
                        "readings": {
                            "day_first": d1.isoformat() if d1 else None,
                            "month_first": d2.isoformat() if d2 else None,
                        },
                        "suggestion": "day_first",
                    },
                )
            )
        if decided in ("day_first", "month_first"):
            order = DateOrder(decided)
        else:
            order = convention.order or DateOrder.DAY_FIRST
        self.date_orders[f.id] = order
        return order

    # --- values ---------------------------------------------------------------------------

    def is_formula_cell(self, key: SheetKey, column: str, row_number: int) -> bool:
        sheet = self.sheets.get(key)
        formula = sheet.formulas.get(column) if sheet is not None else None
        return formula is not None and row_number in formula.per_row

    def parse(self, f: FieldDef, raw: str, order: DateOrder | None) -> cells.Parsed:
        t = f.type
        if t == LogicalType.TEXT:
            text = cells.clean_text(raw)
            if not text or cells.is_blank(text):
                return cells.EMPTY
            if f.max_length and len(text) > f.max_length:
                return cells.unreadable(f"Longer than {f.max_length} characters")
            return cells.Parsed(Certainty.CERTAIN, text)
        if t == LogicalType.INTEGER:
            return cells.parse_integer(raw)
        if t == LogicalType.DECIMAL:
            return cells.parse_number(raw, scale=f.scale, money=f.currency is not None)
        if t == LogicalType.BOOLEAN:
            return cells.parse_boolean(raw)
        if t == LogicalType.DATE:
            return cells.parse_date(raw, order or DateOrder.DAY_FIRST)
        if t == LogicalType.DATETIME:
            return cells.parse_datetime(raw)
        if t == LogicalType.ENUM:
            return self.parse_enum(f, raw)
        return cells.Parsed(Certainty.CERTAIN, cells.clean_text(raw))

    def parse_enum(self, f: FieldDef, raw: str) -> cells.Parsed:
        if cells.is_blank(raw):
            return cells.EMPTY
        wanted = cells.normalize_key(raw)
        for option in f.options or []:
            if wanted in (
                cells.normalize_key(option.key.replace("_", " ")),
                cells.normalize_key(option.label),
            ):
                return cells.Parsed(Certainty.CERTAIN, option.key)
        return cells.unreadable(f"'{cells.clean_text(raw)}' isn't one of the choices")

    def cell_value(
        self,
        table: Table,
        f: FieldDef,
        raw: str,
        key: SheetKey,
        row: DataRow,
        column: str,
        order: DateOrder | None,
        record: StagedRecord,
    ) -> tuple[Any, bool]:
        """Return (value, skip_row). Records review items for anything uncertain."""
        where = dict(
            table_id=table.id,
            field_id=f.id,
            source_file=key[0],
            source_sheet=key[1],
            source_row=row.number,
        )
        parsed = self.parse(f, raw, order)
        if (
            parsed.certainty == Certainty.SUGGESTED
            and f.type == LogicalType.DECIMAL
            and parsed.note.startswith("Has more than")
            and self.is_formula_cell(key, column, row.number)
        ):
            # A formula's result (a margin of 0.415625) is shown rounded to the field's
            # places, as the spreadsheet shows it; nobody typed those digits.
            parsed = cells.Parsed(Certainty.CERTAIN, parsed.value)

        if parsed.certainty == Certainty.CERTAIN:
            return parsed.value, False
        if parsed.certainty == Certainty.EMPTY and not f.required:
            return None, False

        text = cells.clean_text(raw)
        if f.type == LogicalType.ENUM and parsed.certainty == Certainty.UNREADABLE:
            # Answered once per distinct value, not once per row.
            fp = f"unknown_option|{f.id}|{cells.normalize_key(raw)}"
            kind = "unknown_option"
            message = f"'{text}' in '{column}' isn't one of the choices for {f.label}."
            choices = (
                ["use_option", "skip_row"] if f.required else ["use_option", "empty", "skip_row"]
            )
            payload: dict[str, Any] = {
                "value": text,
                "column": column,
                "options": [{"key": o.key, "label": o.label} for o in f.options or []],
            }
        elif parsed.certainty == Certainty.EMPTY:
            fp = f"missing|{f.id}|{key[0]}|{key[1]}|{row.number}"
            kind = "missing_required"
            message = (
                f"{f.label} is empty in row {row.number} of {key[1]}, but every "
                f"{_singular(table.label).lower()} needs one."
            )
            choices = ["value", "skip_row"]
            payload = {"value": "", "column": column}
        else:
            fp = f"value|{f.id}|{key[0]}|{key[1]}|{row.number}"
            kind = "unreadable_value"
            choices = ["value", "skip_row"] if f.required else ["value", "empty", "skip_row"]
            payload = {"value": text, "column": column}
            if parsed.certainty == Certainty.SUGGESTED:
                choices = ["use_suggestion", *choices]
                payload["suggestion"] = parsed.value
                shown = show_money(parsed.value, f.currency) if f.currency else parsed.value
                message = (
                    f"We read '{text}' in '{column}' (row {row.number}) as {shown}. Is that right?"
                )
            else:
                message = (
                    f"We couldn't read '{text}' in '{column}' (row {row.number}) as "
                    f"{_TYPE_WORDS.get(f.type, 'a value')}."
                )

        decided = self.decision(fp) or {}
        choice = decided.get("choice")
        value, skip, settled = None, False, False
        if choice == "skip_row":
            skip, settled = True, True
        elif choice == "empty" and "empty" in choices:
            settled = True
        elif choice == "use_suggestion" and parsed.certainty == Certainty.SUGGESTED:
            value, settled = parsed.value, True
        elif choice == "use_option":
            option = decided.get("option")
            if option in {o.key for o in f.options or []}:
                value, settled = option, True
            else:
                payload["error"] = "Pick one of the choices."
        elif choice == "value":
            typed = self.parse(f, str(decided.get("value", "")), order)
            if typed.certainty == Certainty.CERTAIN:
                value, settled = typed.value, True
            else:
                payload["error"] = "That value doesn't fit this field."
        self.add(
            Item(
                fingerprint=fp,
                kind=kind,
                severity=MUST,
                message=message,
                group_key=f.id,
                choices=choices,
                payload=payload,
                **where,
            ),
            settled=settled,
        )
        if not settled:
            record.needs_check = True
            record.check_reasons.append(message)
        return value, skip

    # --- tables ---------------------------------------------------------------------------

    def run(self) -> MappingResult:
        # Distinct tables first: row tables link to them.
        tables = sorted(
            self.ssd.tables,
            key=lambda t: self.plan.get(t.id, {}).get("one_record_per") != "distinct_title",
        )
        # Tables whose rows are still to be read: a link to one waits until the end.
        self.unmapped = {t.id for t in tables if self.sheet_for(t)[1] is not None}
        self.deferred: list[tuple] = []
        for table in tables:
            key, sheet = self.sheet_for(table)
            if sheet is None:
                continue
            if self.plan[table.id].get("one_record_per") == "distinct_title":
                self.map_distinct(table, key, sheet)
                self.unmapped.discard(table.id)
        for table in self._link_order(tables):
            key, sheet = self.sheet_for(table)
            if sheet is None:
                continue
            if self.plan[table.id].get("one_record_per") != "distinct_title":
                self.map_rows(table, key, sheet)
                self.unmapped.discard(table.id)
        self._resolve_deferred()
        self.sheet_assumptions()
        self.reconcile()
        return MappingResult(self.results, list(self.items.values()), self.reconciliation)

    def _resolve_deferred(self) -> None:
        """Match the links that waited for their target table. A row the owner chose to skip
        is left out now; links other rows made to it are cleared and flagged for a check."""
        dropped: set[str] = set()
        for table, f, raw, key, row, column, record in self.deferred:
            if record.key in dropped:
                continue
            if self.link_value(table, f, raw, key, row, column, record):
                result = self.results[table.id]
                if result.records.pop(record.key, None) is not None:
                    result.rows_skipped += 1
                    dropped.add(record.key)
        if not dropped:
            return
        for names in self.aliases.values():
            for norm in [n for n, k in names.items() if k in dropped]:
                del names[norm]
        for result in self.results.values():
            for rec in result.records.values():
                for fid in [fid for fid, k in rec.links.items() if k in dropped]:
                    del rec.links[fid]
                    rec.needs_check = True
                    rec.check_reasons.append("The record this linked to was left out.")

    def _link_order(self, tables: list[Table]) -> list[Table]:
        """Row tables ordered so a link's target table is mapped before the table linking
        to it (customers before orders), whatever order the design listed them in."""
        targets: dict[str, set[str]] = defaultdict(set)
        for rel in self.ssd.relationships:
            if rel.to_table != rel.from_table:
                targets[rel.from_table].add(rel.to_table)
        ordered: list[Table] = []
        placed: set[str] = set()
        remaining = list(tables)
        while remaining:
            ready = [t for t in remaining if targets[t.id] <= placed | {t.id}]
            if not ready:  # a cycle: keep the design's order for the rest
                ready = remaining[:1]
            for t in ready:
                ordered.append(t)
                placed.add(t.id)
                remaining.remove(t)
        return ordered

    def _columns(self, table: Table, sheet: SheetData):
        for m in self.mappings.get(table.id, []):
            f = table.field_by_id(m.field)
            idx = sheet.column_index(m.column)
            if f is not None and idx is not None:
                yield m, f, idx

    @staticmethod
    def counted(m, f: FieldDef, raw: str, row: DataRow, sheet: SheetData) -> str | int | None:
        """The number a cell's words give for one kind ("5 ripe 5 unripe"). A cell that
        doesn't say leaves the field empty: the text itself is kept in its own field."""
        total_idx = sheet.column_index(m.count.total_column) if m.count.total_column else None
        total = cells.parse_number(row.get(total_idx)) if total_idx is not None else None
        number = count_of(
            cells.clean_text(raw),
            m.count.word,
            list(m.count.kinds),
            Decimal(total.value)
            if total is not None and total.certainty == Certainty.CERTAIN
            else None,
        )
        if number is None:
            return None
        if f.type == LogicalType.INTEGER:
            return int(number) if number == number.to_integral_value() else None
        parsed = cells.parse_number(str(number), scale=f.scale)
        return parsed.value if parsed.certainty == Certainty.CERTAIN else None

    def map_rows(self, table: Table, key: SheetKey, sheet: SheetData) -> None:
        result = self.results[table.id]
        columns = list(self._columns(table, sheet))
        orders = {
            f.id: self.date_order(table, f, key, sheet, idx)
            for _m, f, idx in columns
            if f.type == LogicalType.DATE
        }
        mapped_fields = {f.id for _m, f, _i in columns}
        for row in self.rows_of(key, sheet):
            result.rows_read += 1
            record = StagedRecord(
                key=f"row:{key[0]}:{key[1]}:{row.number}", source_rows=[row.number]
            )
            skip = False
            for m, f, idx in columns:
                raw = row.get(idx)
                if f.type == LogicalType.REFERENCE:
                    rel = self.links.get(f.id)
                    if rel is not None and rel.to_table in self.unmapped:
                        # The target's rows aren't read yet (links both ways, such as
                        # tailors <-> machines): match once every table is read.
                        self.deferred.append((table, f, raw, key, row, m.column, record))
                        continue
                    skip = self.link_value(table, f, raw, key, row, m.column, record) or skip
                    continue
                if m.count is not None:
                    number = self.counted(m, f, raw, row, sheet)
                    if number is not None:
                        record.values[f.id] = number
                    continue
                value, skip_row = self.cell_value(
                    table, f, raw, key, row, m.column, orders.get(f.id), record
                )
                skip = skip or skip_row
                if value is not None:
                    record.values[f.id] = value
            for f in table.fields:
                if f.required and f.id not in mapped_fields and f.default is None:
                    # A required field with no column: flagged once per field, not per row.
                    self.add(
                        Item(
                            fingerprint=f"unmapped_required|{f.id}",
                            kind="design",
                            severity=MUST,
                            message=f"{f.label} is required but none of your columns fill it.",
                            group_key="design",
                            table_id=table.id,
                            field_id=f.id,
                            choices=["accept"],
                        )
                    )
            if skip:
                result.rows_skipped += 1
                continue
            result.records[record.key] = record
            # Other tables can link to this record by its name or by any of its unique
            # identifiers (a code, tag or number), whichever their column holds.
            for kf in link_key_fields(table):
                if record.values.get(kf.id) is not None:
                    self.aliases[table.id].setdefault(
                        cells.normalize_key(str(record.values[kf.id])), record.key
                    )

    def link_value(
        self,
        table: Table,
        f: FieldDef,
        raw: str,
        key: SheetKey,
        row: DataRow,
        column: str,
        record: StagedRecord,
    ) -> bool:
        rel = self.links.get(f.id)
        if rel is None:
            return False
        name = cells.clean_text(raw)
        if not name:
            if f.required:
                value, skip = self.cell_value(
                    table,
                    f.model_copy(update={"type": LogicalType.TEXT}),
                    raw,
                    key,
                    row,
                    column,
                    None,
                    record,
                )
                return skip
            return False
        norm = cells.normalize_key(name)
        target_key = self.aliases[rel.to_table].get(norm)
        if target_key is not None:
            record.links[f.id] = target_key
            return False
        target = self.ssd.table_by_id(rel.to_table)
        fp = f"orphan_link|{f.id}|{norm}"
        if _can_add_from_name(target):
            choices = ["add_record", "skip_row", *([] if f.required else ["empty"])]
        else:
            # A record made from a name alone would leave the table's other required fields
            # empty and stop the whole import, so it isn't offered.
            choices = [*([] if f.required else ["empty"]), "skip_row"]
        decided = (self.decision(fp) or {}).get("choice")
        settled = decided in choices
        self.add(
            Item(
                fingerprint=fp,
                kind="orphan_link",
                severity=MUST,
                message=f"'{name}' in '{column}' doesn't match any of your "
                f"{target.label.lower() if target else 'records'}.",
                group_key=f.id,
                table_id=table.id,
                field_id=f.id,
                source_file=key[0],
                source_sheet=key[1],
                source_row=row.number,
                choices=choices,
                payload={"value": name, "target_table": rel.to_table},
            ),
            settled=settled,
        )
        if decided == "add_record":
            new_key = f"name:{norm}"
            self.results[rel.to_table].records.setdefault(
                new_key, StagedRecord(key=new_key, values=self._title_values(target, name))
            )
            self.aliases[rel.to_table][norm] = new_key
            record.links[f.id] = new_key
            return False
        if decided == "skip_row":
            return True
        if not settled:
            record.needs_check = True
            record.check_reasons.append(
                f"'{name}' in '{column}' doesn't match any of your "
                f"{target.label.lower() if target else 'records'}."
            )
        return False

    def _title_values(self, table: Table | None, name: str) -> dict[str, Any]:
        if table is None:
            return {}
        title = next((f for f in table.fields if f.display_role == "title"), None)
        return {title.id: name} if title else {}

    def map_distinct(self, table: Table, key: SheetKey, sheet: SheetData) -> None:
        result = self.results[table.id]
        columns = list(self._columns(table, sheet))
        title = next((f for f in table.fields if f.display_role == "title"), None)
        title_col = next((idx for _m, f, idx in columns if title and f.id == title.id), None)
        if title is None or title_col is None:
            return
        groups: dict[str, list[DataRow]] = {}
        names: dict[str, str] = {}
        for row in self.rows_of(key, sheet):
            name = cells.clean_text(row.get(title_col))
            if cells.is_blank(name):
                continue
            norm = cells.normalize_key(name)
            groups.setdefault(norm, []).append(row)
            names.setdefault(norm, name)
        result.rows_read = 0  # rows are counted on the main table; this one is derived

        # Possible duplicates: one item per group, merge or keep separate.
        canonical = {norm: norm for norm in groups}
        # An identifier (a receipt or order number) is exact: SAL-10001 and SAL-10002 are
        # never "possibly the same". Names (customers) are checked.
        for members in [] if title.unique else duplicate_groups(names):
            fp = f"duplicate|{table.id}|{'|'.join(members)}"
            choice = (self.decision(fp) or {}).get("choice")
            self.add(
                Item(
                    fingerprint=fp,
                    kind="possible_duplicate",
                    severity=MUST,
                    message=f"Are {_join([names[n] for n in members])} the same "
                    f"{_singular(table.label).lower()}?",
                    group_key=table.id,
                    table_id=table.id,
                    field_id=title.id,
                    source_file=key[0],
                    source_sheet=key[1],
                    choices=["merge", "keep"],
                    payload={
                        "names": [names[n] for n in members],
                        "rows": {names[n]: [r.number for r in groups[n]][:10] for n in members},
                        "suggestion": "keep",
                    },
                ),
                settled=choice in ("merge", "keep"),
            )
            if choice == "merge":
                keep = max(members, key=lambda n: (len(groups[n]), -members.index(n)))
                for n in members:
                    canonical[n] = keep

        for norm, rows in groups.items():
            target = canonical[norm]
            record_key = f"name:{target}"
            self.aliases[table.id][norm] = record_key
            record = result.records.get(record_key)
            if record is None:
                record = StagedRecord(key=record_key, values={title.id: names[target]})
                result.records[record_key] = record
            record.source_rows.extend(r.number for r in rows)
            first = groups[target][0] if target in groups else rows[0]
            for m, f, idx in columns:
                if m.count is not None or f.id == title.id:
                    continue
                if f.id in record.values or f.id in record.links:
                    continue
                if f.type == LogicalType.REFERENCE:
                    # A receipt's customer: matched like any link, from its first row.
                    raw = next((r.get(idx) for r in rows if not cells.is_blank(r.get(idx))), None)
                    row = next((r for r in rows if not cells.is_blank(r.get(idx))), first)
                    rel = self.links.get(f.id)
                    if raw is None or rel is None:
                        continue
                    if rel.to_table in self.unmapped and rel.to_table != table.id:
                        self.deferred.append((table, f, raw, key, row, m.column, record))
                    else:
                        self.link_value(table, f, raw, key, row, m.column, record)
                    continue
                order = (
                    self.date_order(table, f, key, sheet, idx)
                    if f.type == LogicalType.DATE
                    else None
                )
                raw = next(
                    (r.get(idx) for r in rows if not cells.is_blank(r.get(idx))), first.get(idx)
                )
                parsed = self.parse(f, raw, order)
                if parsed.certainty == Certainty.CERTAIN:
                    record.values[f.id] = parsed.value

    # --- assumptions and reconciliation --------------------------------------------------

    def sheet_assumptions(self) -> None:
        used = {
            (p.get("source_file"), p.get("source_sheet"))
            for p in self.plan.values()
            if p.get("source_file")
        }
        for key in sorted(used, key=lambda k: (k[0] or "", k[1] or "")):
            sheet = self.sheets.get(key)
            if sheet is None:
                continue
            if sheet.blank_rows:
                self.add(
                    Item(
                        fingerprint=f"blank_rows|{key[0]}|{key[1]}",
                        kind="dropped_blank_rows",
                        severity=ASSUMED,
                        message=f"Skipped {sheet.blank_rows} empty row(s) in {key[1]}.",
                        source_file=key[0],
                        source_sheet=key[1],
                    )
                )
            if sheet.empty_columns:
                self.add(
                    Item(
                        fingerprint=f"empty_columns|{key[0]}|{key[1]}",
                        kind="dropped_empty_columns",
                        severity=ASSUMED,
                        message=f"Skipped {len(sheet.empty_columns)} empty column(s) in {key[1]}.",
                        source_file=key[0],
                        source_sheet=key[1],
                    )
                )

    def reconcile(self) -> None:
        for table in self.ssd.tables:
            p = self.plan.get(table.id) or {}
            key, sheet = self.sheet_for(table)
            if sheet is None or p.get("one_record_per") == "distinct_title":
                continue
            result = self.results[table.id]
            rows = result.rows_read
            imported = len(result.records)
            skipped = result.rows_skipped
            self.reconciliation.append(
                {
                    "kind": "count",
                    "table_id": table.id,
                    "label": table.label,
                    "source": rows,
                    "imported": imported,
                    "skipped_by_owner": skipped,
                    "matches": imported + skipped == rows,
                    "file": key[0],
                    "sheet": key[1],
                }
            )
            for m, f, idx in self._columns(table, sheet):
                if m.count is not None or f.type != LogicalType.DECIMAL or f.currency is None:
                    continue
                if f.rule is not None:
                    # Worked out by its rule (ADR-32): filled in or live, not the file's own
                    # number, so there is nothing to reconcile it against.
                    continue
                self.reconcile_money(table, f, key, sheet, idx, m.column)

    def reconcile_money(self, table, f, key, sheet, idx, column) -> None:
        """Compare an amount column's total in the file with what would be imported.

        Values the owner typed in, or chose to leave empty, are their corrections: they
        count on both sides, so fixing "paid half" to 1,000 doesn't show as a mismatch.
        """
        result = self.results[table.id]
        kept_rows = {n for r in result.records.values() for n in r.source_rows}
        source_total = Decimal(0)  # the file's readable values, for rows being imported
        all_rows_total = Decimal(0)  # every data row, to compare with the file's totals row
        corrections = 0
        row_values: dict[int, Decimal] = {}
        for row in self.rows_of(key, sheet):
            parsed = cells.parse_number(row.get(idx), scale=f.scale, money=True)
            value = Decimal(parsed.value) if parsed.value is not None else Decimal(0)
            all_rows_total += value
            row_values[row.number] = value
            if row.number not in kept_rows:
                continue
            decided = self.decision(f"value|{f.id}|{key[0]}|{key[1]}|{row.number}") or {}
            if decided.get("choice") == "value":
                typed = cells.parse_number(str(decided.get("value", "")), scale=f.scale, money=True)
                if typed.certainty == Certainty.CERTAIN:
                    value, corrections = Decimal(typed.value), corrections + 1
            elif decided.get("choice") == "empty":
                value, corrections = Decimal(0), corrections + 1
            source_total += value
        imported = sum(
            (Decimal(r.values[f.id]) for r in result.records.values() if f.id in r.values),
            Decimal(0),
        )
        entry: dict[str, Any] = {
            "kind": "total",
            "table_id": table.id,
            "field_id": f.id,
            "label": f"{table.label} {f.label.lower()}",
            "currency": f.currency,
            "source": money_text(source_total),
            "imported": money_text(imported),
            "matches": source_total == imported,
            "difference": money_text(imported - source_total),
            "corrected_by_owner": corrections,
            "file": key[0],
            "sheet": key[1],
        }

        file_totals = []
        for row in sheet.totals_rows:
            fp = f"totals_row|{key[0]}|{key[1]}|{row.number}"
            undone = (self.decision(fp) or {}).get("choice") == "undo"
            parsed = cells.parse_number(row.get(idx), scale=f.scale, money=True)
            if not undone and parsed.value is not None:
                file_totals.append((row.number, Decimal(parsed.value), row.covers))
        for row_number, stated, covers in file_totals:
            # A subtotal is checked against the rows it covers.
            if covers is None:
                continue
            covered = sum(
                (v for n, v in row_values.items() if covers[0] <= n <= covers[1]), Decimal(0)
            )
            if stated != covered:
                self.add(
                    Item(
                        fingerprint=f"recon_file_total|{f.id}|{row_number}",
                        kind="reconciliation_mismatch",
                        severity=MUST,
                        message=f"Row {row_number} of {key[1]} adds up rows {covers[0]} to "
                        f"{covers[1]} as {show_money(stated, f.currency)} for '{column}', but "
                        f"those rows add up to {show_money(covered, f.currency)}.",
                        group_key="totals",
                        table_id=table.id,
                        field_id=f.id,
                        source_file=key[0],
                        source_sheet=key[1],
                        source_row=row_number,
                        choices=["accept"],
                        payload={
                            "stated": money_text(stated),
                            "computed": money_text(covered),
                            "difference": money_text(covered - stated),
                            "currency": f.currency,
                        },
                    )
                )
        file_totals = [t for t in file_totals if t[2] is None]
        if file_totals:
            row_number, stated, _covers = file_totals[-1]
            entry["file_total"] = money_text(stated)
            entry["file_total_row"] = row_number
            entry["file_total_matches"] = stated == all_rows_total
            if stated != all_rows_total:
                self.add(
                    Item(
                        fingerprint=f"recon_file_total|{f.id}|{row_number}",
                        kind="reconciliation_mismatch",
                        severity=MUST,
                        message=f"The total row in {key[1]} (row {row_number}) says "
                        f"{show_money(stated, f.currency)} for '{column}', but the rows add "
                        f"up to {show_money(all_rows_total, f.currency)}.",
                        group_key="totals",
                        table_id=table.id,
                        field_id=f.id,
                        source_file=key[0],
                        source_sheet=key[1],
                        source_row=row_number,
                        choices=["accept"],
                        payload={
                            "stated": money_text(stated),
                            "computed": money_text(all_rows_total),
                            "difference": money_text(all_rows_total - stated),
                            "currency": f.currency,
                        },
                    )
                )

        if not entry["matches"]:
            fp = f"recon_total|{f.id}|{entry['source']}|{entry['imported']}"
            entry["accepted"] = (self.decision(fp) or {}).get("choice") == "accept"
            self.add(
                Item(
                    fingerprint=fp,
                    kind="reconciliation_mismatch",
                    severity=MUST,
                    message=f"{table.label} {f.label.lower()} adds up to "
                    f"{show_money(entry['imported'], f.currency)}, but your file adds up "
                    f"to {show_money(entry['source'], f.currency)}. Fix the values above, "
                    "or accept the difference.",
                    group_key="totals",
                    table_id=table.id,
                    field_id=f.id,
                    source_file=key[0],
                    source_sheet=key[1],
                    choices=["accept"],
                    payload={
                        "stated": entry["source"],
                        "computed": entry["imported"],
                        "difference": entry["difference"],
                        "currency": f.currency,
                    },
                )
            )
        self.reconciliation.append(entry)


_TYPE_WORDS = {
    LogicalType.INTEGER: "a whole number",
    LogicalType.DECIMAL: "an amount",
    LogicalType.BOOLEAN: "yes or no",
    LogicalType.DATE: "a date",
    LogicalType.DATETIME: "a date and time",
    LogicalType.ENUM: "one of the choices",
}


def _singular(label: str) -> str:
    from apps.ai.proposal import singular

    return singular(label)


def _join(names: list[str]) -> str:
    quoted = [f"'{n}'" for n in names]
    if len(quoted) <= 2:
        return " and ".join(quoted)
    return ", ".join(quoted[:-1]) + " and " + quoted[-1]


def run_mapping(
    ssd: SSD,
    plan: dict[str, dict[str, Any]],
    sheets: dict[SheetKey, SheetData],
    decisions: dict[str, dict[str, Any]] | None = None,
    known: dict[str, dict[str, str]] | None = None,
) -> MappingResult:
    return _Mapper(ssd, plan, sheets, decisions or {}, known).run()


def _can_add_from_name(table: Table | None) -> bool:
    """Can a record of ``table`` be made from a name alone (an unmatched link value)? Not
    when another field must be filled and nothing fills it (no default, number or rule)."""
    if table is None:
        return False
    return not any(
        f.required
        and f.display_role != "title"
        and f.default is None
        and f.generated is None
        and f.rule is None
        and f.balance is None
        for f in table.fields
    )
