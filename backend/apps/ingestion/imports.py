"""Imports after activation: add more spreadsheets and bring their rows into existing tables
(spec section 15 "Imports", Phase 5 "transactional import").

Only the owner or an admin imports (section 5). The flow:

1. ``create_import`` stores the upload and guesses the sheet, the table and which column
   fills which field (from the column names the workspace was built from and the field
   labels).
2. ``refresh`` runs the same mapping code as activation (``run_mapping``) on that one sheet,
   with names in link columns matched against the records already in the workspace. Every
   uncertainty becomes an item to decide, keyed by a stable fingerprint, so decisions survive
   changes to the column choices. Rows whose name matches a record that's already there are
   left out by default (re-adding an updated sheet doesn't double the customers).
3. ``start_import`` queues the import once nothing is left to decide; ``run_import`` writes
   every record in one transaction through the record store. Rows the store still refuses
   (a phone number another customer already has) are left out and listed in the report; the
   rest go in together, or nothing does.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.schema_registry.ssd import SSD, LogicalType, Table
from apps.schema_registry.ssd.models import SourceMapping, Transform
from apps.storage.errors import ImportValidationError, StorageError
from apps.storage.models import BusinessRecord, RecordOrigin
from apps.storage.store import get_record_store
from apps.tenancy.models import Workspace

from . import cells
from .mapping import ASSUMED, MUST, Item, MappingResult, link_key_fields, run_mapping
from .models import DataImport, SourceFile
from .profiling import SheetData
from .uploads import delete_upload, load_source, store_upload

logger = logging.getLogger("syntropy.imports")

PREVIEW_ROWS = 8
MAX_ITEMS = 1000
MAX_PROBLEMS = 50
IMPORTABLE = {t.value for t in LogicalType}
_IN_FLIGHT = (DataImport.Status.QUEUED, DataImport.Status.RUNNING)
_EDITABLE = (DataImport.Status.DRAFT, DataImport.Status.FAILED)


class ImportFailed(Exception):
    """A problem the owner can understand; the message is shown to them."""


# --- Helpers -----------------------------------------------------------------------------


def require_active(workspace: Workspace) -> None:
    """Imports need a published structure: an activated workspace (or the seeded example)."""
    from apps.schema_registry import registry

    if (
        workspace.status == Workspace.Status.ARCHIVED
        or registry.get_active_version(workspace) is None
    ):
        raise ValidationError(
            {"non_field": ["Finish setting up your workspace before adding more files."]}
        )


def _ssd(workspace: Workspace) -> SSD:
    return get_record_store(workspace).schema.ssd


def _title(table: Table):
    return next((f for f in table.fields if f.display_role == "title"), None)


def existing_names(workspace: Workspace, table: Table) -> dict[str, str]:
    """{normalized name or identifier: "existing:<record id>"} for the records already in a
    table, so a link can name a record by its title or by a unique code, tag or number."""
    fields = link_key_fields(table)
    if not fields:
        return {}
    names: dict[str, str] = {}
    rows = BusinessRecord.objects.filter(workspace=workspace, table_id=table.id).values_list(
        "id", *(f"data__{f.id}" for f in fields)
    )
    for rid, *values in rows.iterator(chunk_size=2000):
        for value in values:
            if value is not None:
                names.setdefault(cells.normalize_key(str(value)), f"existing:{rid}")
    return names


def _sheet(imp: DataImport) -> SheetData | None:
    source = imp.source_file
    if source is None or source.status != SourceFile.Status.READY or not imp.sheet:
        return None
    for sheet in load_source(source).sheets:
        if sheet.name == imp.sheet:
            return sheet
    return None


def importable_fields(table: Table):
    # Worked-out fields such as In stock (ADR-29) are never filled from a file.
    return [f for f in table.fields if f.type in IMPORTABLE and not f.computed]


def suggest_columns(ssd: SSD, table: Table, headers: list[str]) -> dict[str, str]:
    """Which column fills which field: the column names the workspace was built from first,
    then the field's label or key. Each field is filled by one column at most."""
    known = {
        cells.normalize_key(m.column): m.field
        for m in ssd.source_mappings
        if m.table == table.id and m.count is None
    }
    fields = importable_fields(table)
    out: dict[str, str] = {}
    used: set[str] = set()
    for header in headers:
        norm = cells.normalize_key(header)
        fid = known.get(norm)
        if fid is None:
            for f in fields:
                if norm in (
                    cells.normalize_key(f.label),
                    cells.normalize_key(f.key.replace("_", " ")),
                ):
                    fid = f.id
                    break
        if fid and fid not in used and table.field_by_id(fid) is not None:
            out[header] = fid
            used.add(fid)
    return out


def suggest_table(ssd: SSD, sheet: SheetData) -> tuple[Table | None, dict[str, str]]:
    """The table whose fields most of the sheet's columns fill (ties: the table the sheet's
    name matches)."""
    best: tuple[int, int, Table | None, dict[str, str]] = (0, 0, None, {})
    sheet_name = cells.normalize_key(sheet.name)
    for table in ssd.tables:
        columns = suggest_columns(ssd, table, sheet.headers)
        named = int(
            sheet_name in (cells.normalize_key(table.label), cells.normalize_key(table.key))
        )
        score = (len(columns), named)
        if score > best[:2]:
            best = (*score, table, columns)
    return best[2], best[3]


# --- Create, change, refresh ---------------------------------------------------------------


def create_import(workspace: Workspace, user, uploaded) -> DataImport:
    require_active(workspace)
    source = store_upload(workspace, user, uploaded, purpose=SourceFile.Purpose.IMPORT)
    imp = DataImport.objects.create(
        workspace=workspace, created_by=user, source_file=source, file_name=source.name
    )
    if source.status != SourceFile.Status.READY:
        imp.status = DataImport.Status.FAILED
        imp.error = source.error or "We couldn't read this file."
        imp.save(update_fields=["status", "error"])
        return imp
    ssd = _ssd(workspace)
    sheets = [s for s in load_source(source).sheets if s.rows]
    if not sheets:
        imp.status = DataImport.Status.FAILED
        imp.error = "This file has no rows to bring in."
        imp.save(update_fields=["status", "error"])
        return imp
    # The sheet that fits a table best.
    choice = max(sheets, key=lambda s: len(suggest_table(ssd, s)[1]))
    table, columns = suggest_table(ssd, choice)
    imp.sheet = choice.name
    if table is not None:
        imp.table_id = table.id
        imp.columns = columns
    imp.save(update_fields=["sheet", "table_id", "columns"])
    refresh(imp)
    return imp


def change_import(imp: DataImport, data: dict[str, Any]) -> DataImport:
    """The owner picks another sheet, table or column choices (draft and failed only)."""
    if imp.status not in _EDITABLE:
        raise ValidationError({"non_field": ["This import has already run."]})
    ssd = _ssd(imp.workspace)
    if "sheet" in data and data["sheet"] != imp.sheet:
        names = {s["name"] for s in (imp.source_file.profile if imp.source_file else [])}
        if data["sheet"] not in names:
            raise ValidationError({"sheet": ["This file has no sheet with that name."]})
        imp.sheet = data["sheet"]
        if "columns" not in data:
            imp.columns = {}
            if "table_id" not in data:
                data["table_id"] = imp.table_id
    if "table_id" in data and (data["table_id"] != imp.table_id or not imp.columns):
        table = ssd.table_by_id(data["table_id"])
        if table is None:
            raise ValidationError({"table_id": ["Pick one of your tables."]})
        imp.table_id = table.id
        if "columns" not in data:
            sheet = _sheet(imp)
            imp.columns = suggest_columns(ssd, table, sheet.headers if sheet else [])
    if "columns" in data:
        table = ssd.table_by_id(imp.table_id)
        if table is None:
            raise ValidationError({"table_id": ["Pick a table first."]})
        sheet = _sheet(imp)
        headers = set(sheet.headers if sheet else [])
        allowed = {f.id for f in importable_fields(table)}
        columns: dict[str, str] = {}
        for header, fid in (data["columns"] or {}).items():
            if not fid:
                continue
            if header not in headers:
                raise ValidationError({"columns": [f"There's no column called '{header}'."]})
            if fid not in allowed:
                raise ValidationError({"columns": [f"'{header}' can't fill that field."]})
            if fid in columns.values():
                field = table.field_by_id(fid)
                raise ValidationError(
                    {"columns": [f"Two columns fill {field.label if field else fid}; pick one."]}
                )
            columns[header] = fid
        imp.columns = columns
    if imp.status == DataImport.Status.FAILED and imp.source_file is not None:
        imp.status, imp.error = DataImport.Status.DRAFT, ""
    imp.save(update_fields=["sheet", "table_id", "columns", "status", "error"])
    refresh(imp)
    return imp


def missing_required(table: Table, columns: dict[str, str]) -> list[str]:
    filled = set(columns.values())
    return [
        f.label
        for f in table.fields
        if f.required and f.default is None and f.id not in filled and f.type in IMPORTABLE
    ]


def _count_mappings(
    ssd: SSD, table: Table, sheet: SheetData, columns: dict[str, str]
) -> list[SourceMapping]:
    """Numbers read from a text column's words at setup ("5 ripe 5 unripe") are read the
    same way from a later file with that column, unless one of its columns fills them."""
    headers = {cells.normalize_key(h): h for h in sheet.headers}
    out = []
    for m in ssd.source_mappings:
        if m.table != table.id or m.count is None or m.field in columns.values():
            continue
        column = headers.get(cells.normalize_key(m.column))
        if column is None or table.field_by_id(m.field) is None:
            continue
        total = headers.get(cells.normalize_key(m.count.total_column or ""))
        count = m.count.model_copy(update={"total_column": total})
        out.append(m.model_copy(update={"column": column, "count": count}))
    return out


class _Run:
    """One mapping run for an import: the result plus what the import adds on top."""

    def __init__(self, imp: DataImport, ssd: SSD, table: Table, sheet: SheetData):
        self.imp, self.ssd, self.table, self.sheet = imp, ssd, table, sheet
        mappings = [
            SourceMapping.model_construct(
                id=f"map_import_{i}",
                source_file=imp.file_name,
                sheet=imp.sheet,
                column=column,
                table=table.id,
                field=fid,
                transform=Transform.NONE,
            )
            for i, (column, fid) in enumerate(imp.columns.items())
            if table.field_by_id(fid) is not None
        ]
        mappings += _count_mappings(ssd, table, sheet, imp.columns)
        mapped_ssd = ssd.model_copy(update={"source_mappings": mappings})
        plan = {
            table.id: {
                "source_file": imp.file_name,
                "source_sheet": imp.sheet,
                "one_record_per": "row",
            }
        }
        known = {
            rel.to_table: existing_names(imp.workspace, ssd.table_by_id(rel.to_table))
            for rel in ssd.relationships
            if rel.from_table == table.id and ssd.table_by_id(rel.to_table) is not None
        }
        self.result: MappingResult = run_mapping(
            mapped_ssd,
            plan,
            {(imp.file_name, imp.sheet): sheet},
            {**_settled_dates(imp.workspace), **imp.decisions},
            known,
        )
        self.items = [i for i in self.result.items if i.kind != "design"]
        self.duplicates = self._duplicates()
        self.missing = missing_required(table, imp.columns)

    def _duplicates(self) -> set[str]:
        """Rows naming a record that's already in the table: left out unless the owner
        says to add them anyway (never when names must be unique)."""
        title = _title(self.table)
        if title is None or title.id not in self.imp.columns.values():
            return set()
        have = existing_names(self.imp.workspace, self.table)
        staged = self.result.tables[self.table.id].records
        keys = {
            key
            for key, record in staged.items()
            if cells.normalize_key(str(record.values.get(title.id, ""))) in have
        }
        if not keys:
            return set()
        fp = f"already_exists|{self.table.id}"
        undone = (self.imp.decisions.get(fp) or {}).get("choice") == "undo" and not title.unique
        n = len(keys)
        self.items.append(
            Item(
                fingerprint=fp,
                kind="already_exists",
                severity=ASSUMED,
                message=(
                    f"{n:,} row{'s' if n != 1 else ''} name{'s' if n == 1 else ''} "
                    f"{self.table.label.lower()} you already have, so we'll leave "
                    f"{'them' if n != 1 else 'it'} out."
                ),
                table_id=self.table.id,
                field_id=title.id,
                source_file=self.imp.file_name,
                source_sheet=self.imp.sheet,
                choices=[] if title.unique else ["undo"],
                undoable=not title.unique,
                payload={"count": n},
                settled=undone,
            )
        )
        return set() if undone else keys

    @property
    def open_must(self) -> int:
        return sum(1 for i in self.items if i.severity == MUST and not i.settled)

    def counts(self) -> dict[str, int]:
        target = self.result.tables[self.table.id]
        new = sum(len(t.records) for tid, t in self.result.tables.items() if tid != self.table.id)
        return {
            "rows": target.rows_read,
            "ready": len(target.records) - len(self.duplicates),
            "skipped": target.rows_skipped,
            "duplicates": len(self.duplicates),
            "new_linked": new,
            "open": self.open_must,
        }

    def preview(self) -> dict[str, Any]:
        staged = self.result.tables[self.table.id].records
        columns = list(self.imp.columns)
        idx = {c: self.sheet.column_index(c) for c in columns}
        rows = []
        for row in self.sheet.rows[:PREVIEW_ROWS]:
            key = f"row:{self.imp.file_name}:{self.imp.sheet}:{row.number}"
            record = staged.get(key)
            if record is None:
                state = "skip"
            elif key in self.duplicates:
                state = "duplicate"
            elif record.needs_check:
                state = "check"
            else:
                state = "ready"
            rows.append(
                {
                    "row": row.number,
                    "cells": [row.get(idx[c]) if idx[c] is not None else "" for c in columns],
                    "state": state,
                }
            )
        return {"columns": columns, "rows": rows}

    def item_dicts(self) -> list[dict[str, Any]]:
        out = []
        for item in self.items[:MAX_ITEMS]:
            decided = self.imp.decisions.get(item.fingerprint)
            out.append(
                {
                    "id": item.fingerprint,
                    "kind": item.kind,
                    "severity": item.severity,
                    "group_key": item.group_key,
                    "message": item.message,
                    "table_id": item.table_id or "",
                    "field_id": item.field_id or "",
                    "source_file": item.source_file or "",
                    "source_sheet": item.source_sheet or "",
                    "source_row": item.source_row,
                    "choices": item.choices,
                    "payload": item.payload,
                    "undoable": item.undoable,
                    "status": "resolved" if decided and item.settled else "open",
                    "resolution": decided if item.settled else None,
                }
            )
        return out


def _settled_dates(workspace: Workspace) -> dict[str, dict[str, Any]]:
    """Date orders the owner already chose when the workspace was set up, so a later file
    with the same columns isn't asked again (the fingerprint is per field)."""
    from .models import ReviewItem

    rows = ReviewItem.objects.filter(
        workspace=workspace, kind="ambiguous_date", status=ReviewItem.Status.RESOLVED
    ).values_list("fingerprint", "resolution")
    return {fp: res for fp, res in rows if res}


def _run(imp: DataImport) -> _Run | None:
    ssd = _ssd(imp.workspace)
    table = ssd.table_by_id(imp.table_id) if imp.table_id else None
    sheet = _sheet(imp)
    if table is None or sheet is None:
        return None
    return _Run(imp, ssd, table, sheet)


def refresh(imp: DataImport) -> _Run | None:
    run = _run(imp)
    if run is None:
        imp.items, imp.counts, imp.preview = [], {}, {}
    else:
        imp.items = run.item_dicts()
        imp.counts = {**run.counts(), "missing_required": len(run.missing)}
        imp.preview = run.preview()
    imp.save(update_fields=["items", "counts", "preview"])
    return run


def can_run(imp: DataImport, run: _Run | None = None) -> bool:
    counts = imp.counts or {}
    return (
        imp.status in _EDITABLE
        and imp.source_file_id is not None
        and bool(imp.table_id)
        and not counts.get("missing_required")
        and not counts.get("open")
        and (counts.get("ready", 0) + counts.get("new_linked", 0)) > 0
    )


def decide(imp: DataImport, decisions: list[dict[str, Any]]) -> DataImport:
    """Per-item or per-group decisions, as on the review screen, then a re-run."""
    if imp.status not in _EDITABLE:
        raise ValidationError({"non_field": ["This import has already run."]})
    items = {i["id"]: i for i in imp.items}
    ordered = sorted(decisions, key=lambda d: 0 if "group" in d else 1)
    for decision in ordered:
        choice = decision.get("choice")
        if "group" in decision:
            group = decision["group"] or {}
            targets = [
                i
                for i in imp.items
                if i["kind"] == group.get("kind") and i["group_key"] == group.get("group_key", "")
            ]
        else:
            targets = [items[decision["item"]]] if decision.get("item") in items else []
        if not targets:
            raise ValidationError({"decisions": ["One of these items no longer exists."]})
        for item in targets:
            if choice == "reopen":
                imp.decisions.pop(item["id"], None)
                continue
            if choice not in item["choices"]:
                raise ValidationError(
                    {"decisions": [f"'{choice}' isn't an option for: {item['message']}"]}
                )
            resolution: dict[str, Any] = {"choice": choice}
            if choice == "value":
                value = str(decision.get("value", "")).strip()
                if not value:
                    raise ValidationError({"decisions": ["Type the correct value."]})
                resolution["value"] = value[:500]
            if choice == "use_option":
                resolution["option"] = str(decision.get("option", ""))
            imp.decisions[item["id"]] = resolution
    if imp.status == DataImport.Status.FAILED:
        imp.status, imp.error = DataImport.Status.DRAFT, ""
    imp.save(update_fields=["decisions", "status", "error"])
    refresh(imp)
    return imp


def discard(imp: DataImport) -> None:
    if imp.status not in _EDITABLE:
        raise ValidationError({"non_field": ["An import that ran stays in the history."]})
    source = imp.source_file
    imp.delete()
    if source is not None and not source.imports.exists():
        delete_upload(source)


# --- Run -----------------------------------------------------------------------------------


def start_import(imp: DataImport, user) -> DataImport:
    with transaction.atomic():
        imp = DataImport.objects.select_for_update().get(pk=imp.pk)
        if imp.status in _IN_FLIGHT:
            return imp
        require_active(imp.workspace)
        refresh(imp)
        if imp.counts.get("missing_required"):
            raise ValidationError(
                {"non_field": ["Some fields every record needs have no column. Pick them first."]}
            )
        if imp.counts.get("open"):
            n = imp.counts["open"]
            raise ValidationError(
                {
                    "non_field": [
                        f"{n} thing{'s' if n != 1 else ''} still need"
                        f"{'s' if n == 1 else ''} your decision."
                    ]
                }
            )
        if not can_run(imp):
            raise ValidationError({"non_field": ["There's nothing to bring in."]})
        imp.status = DataImport.Status.QUEUED
        imp.error = ""
        imp.imported_by = user
        imp.save(update_fields=["status", "error", "imported_by"])
        enqueue(imp)
    return imp


def enqueue(imp: DataImport) -> None:
    from .tasks import run_import as task

    args = (str(imp.workspace_id), str(imp.id))

    def send() -> None:
        try:
            task.delay(*args)
        except Exception:
            logger.exception("Couldn't queue the import; running it now")
            task.apply(args=args)

    transaction.on_commit(send)


def record_id(imp: DataImport, table_id: str, key: str) -> uuid.UUID:
    return uuid.uuid5(imp.id, f"{table_id}|{key}")


def run_import(imp: DataImport) -> DataImport:
    with transaction.atomic():
        imp = DataImport.objects.select_for_update().select_related("workspace").get(pk=imp.pk)
        if imp.status not in _IN_FLIGHT:
            return imp
        imp.status = DataImport.Status.RUNNING
        imp.save(update_fields=["status"])

    try:
        with transaction.atomic():
            imp = DataImport.objects.select_for_update().select_related("workspace").get(pk=imp.pk)
            run = _run(imp)
            if run is None:
                raise ImportFailed("The file or the table for this import is gone.")
            if run.missing or run.open_must:
                raise ImportFailed(
                    "Something changed in your records or choices. Check this import again."
                )
            report = _write(imp, run)
            imp.status = DataImport.Status.DONE
            imp.report = report
            imp.finished_at = timezone.now()
            imp.save(update_fields=["status", "report", "finished_at"])
            _after(imp, run, report)
    except (ImportFailed, StorageError) as exc:
        message = str(exc) if isinstance(exc, ImportFailed) else f"{exc.message} Nothing was saved."
        logger.warning("Import failed", extra={"error_code": type(exc).__name__})
        DataImport.objects.filter(pk=imp.pk).update(
            status=DataImport.Status.FAILED, error=message[:500], finished_at=timezone.now()
        )
        imp.refresh_from_db()
    except Exception:
        logger.exception("Import failed unexpectedly")
        DataImport.objects.filter(pk=imp.pk).update(
            status=DataImport.Status.FAILED,
            error="Something went wrong while bringing in your records. Nothing was saved. "
            "Please try again.",
            finished_at=timezone.now(),
        )
        imp.refresh_from_db()
    if imp.status == DataImport.Status.DONE:
        _refresh_insights(imp.workspace)
    return imp


def _write(imp: DataImport, run: _Run) -> dict[str, Any]:
    store = get_record_store(imp.workspace)
    ssd = run.ssd
    target_of = {r.from_field: r.to_table for r in ssd.relationships}
    staged: dict[str, list] = {}
    for table_id, result in run.result.tables.items():
        records = [
            r
            for key, r in result.records.items()
            if not (table_id == run.table.id and key in run.duplicates)
        ]
        if records:
            staged[table_id] = records

    def link(field_id: str, key: str) -> str:
        if key.startswith("existing:"):
            return key.split(":", 1)[1]
        return str(record_id(imp, target_of[field_id], key))

    problems: list[dict[str, Any]] = []
    dropped = 0
    for _attempt in range(10):
        batches = []
        for table_id, records in staged.items():
            rows = []
            for r in records:
                values = dict(r.values)
                for fid, key in r.links.items():
                    values[fid] = link(fid, key)
                rows.append(values)
            ids = [record_id(imp, table_id, r.key) for r in records]
            batches.append((table_id, rows, ids))
        try:
            with transaction.atomic():
                store.import_tables(batches, actor=imp.imported_by)
            break
        except ImportValidationError as exc:
            records = staged.get(exc.table_id or "", [])
            if not records or not exc.row_errors:
                raise
            table = ssd.table_by_id(exc.table_id)
            labels = {f.id: f.label for f in table.fields} if table else {}
            for index in sorted(exc.row_errors, reverse=True):
                record = records.pop(index)
                dropped += 1
                if len(problems) < MAX_PROBLEMS:
                    detail = "; ".join(
                        f"{labels.get(fid, fid)}: {' '.join(msgs)}"
                        for fid, msgs in exc.row_errors[index].items()
                    )
                    problems.append(
                        {
                            "row": record.source_rows[0] if record.source_rows else None,
                            "table": table.label if table else exc.table_id,
                            "message": detail,
                        }
                    )
            if not records:
                staged.pop(exc.table_id, None)
            if not staged:
                raise ImportFailed(
                    "None of the rows could be saved. "
                    + (problems[0]["message"] if problems else "")
                ) from None
    else:
        raise ImportFailed("Too many rows couldn't be saved. Nothing was imported.")

    origins = [
        RecordOrigin(
            workspace=imp.workspace,
            table_id=table_id,
            record_id=record_id(imp, table_id, r.key),
            source_file=imp.file_name[:255],
            source_sheet=imp.sheet[:255],
            source_rows=sorted(set(r.source_rows))[:500],
        )
        for table_id, records in staged.items()
        for r in records
        if r.source_rows
    ]
    RecordOrigin.objects.bulk_create(origins, batch_size=1000)
    counts = {table_id: len(records) for table_id, records in staged.items()}
    target = run.result.tables[run.table.id]
    return {
        "tables": counts,
        "added": counts.get(run.table.id, 0),
        "new_linked": sum(n for tid, n in counts.items() if tid != run.table.id),
        "duplicates": len(run.duplicates),
        "skipped": target.rows_skipped + dropped,
        "problems": problems,
        "rows": target.rows_read,
    }


def _after(imp: DataImport, run: _Run, report: dict[str, Any]) -> None:
    from apps.audit.log import record
    from apps.notifications.models import Notification

    label = run.table.label
    added = report["added"]
    summary = f"Imported {added:,} {label.lower()} from {imp.file_name}"
    record(
        imp.workspace,
        "import",
        summary,
        actor=imp.imported_by,
        table_id=run.table.id,
        data={"import": str(imp.id), "tables": report["tables"], "skipped": report["skipped"]},
    )
    if imp.imported_by is not None:
        body = f"{added:,} added to {label}."
        if report["skipped"]:
            body += f" {report['skipped']:,} left out."
        Notification.objects.create(
            user=imp.imported_by,
            workspace=imp.workspace,
            kind="import_done",
            title=f"{imp.file_name} is in",
            body=body,
            link=f"/w/{imp.workspace.slug}/imports/{imp.id}",
        )


def _refresh_insights(workspace: Workspace) -> None:
    from apps.insights.services import refresh as refresh_insights

    try:
        refresh_insights(Workspace.objects.get(pk=workspace.pk))
    except Exception:
        logger.exception("Insight refresh after import failed; the nightly refresh will retry")


def group_items(imp: DataImport, ssd: SSD) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Must-decide items grouped as on the review screen, and the assumptions."""
    from .review import GROUP_ORDER, GROUP_TITLES, ITEMS_PER_GROUP

    field_labels = {f.id: f.label for t in ssd.tables for f in t.fields}
    table_labels = {t.id: t.label for t in ssd.tables}
    must = [i for i in imp.items if i["severity"] == MUST]
    assumed = [i for i in imp.items if i["severity"] != MUST]
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in must:
        grouped[(item["kind"], item["group_key"])].append(item)
    groups = []
    for (kind, group_key), members in sorted(
        grouped.items(),
        key=lambda kv: (GROUP_ORDER.index(kv[0][0]) if kv[0][0] in GROUP_ORDER else 99, kv[0][1]),
    ):
        title = GROUP_TITLES.get(kind, kind.replace("_", " ").capitalize())
        if group_key in field_labels:
            title = f"{title}: {field_labels[group_key]}"
        elif group_key in table_labels:
            title = f"{title}: {table_labels[group_key]}"
        shared = set(members[0]["choices"])
        for m in members[1:]:
            shared &= set(m["choices"])
        groups.append(
            {
                "kind": kind,
                "group_key": group_key,
                "title": title,
                "severity": MUST,
                "open": sum(1 for m in members if m["status"] == "open"),
                "total": len(members),
                "choices": [
                    c
                    for c in members[0]["choices"]
                    if c in shared and c not in ("value", "use_option")
                ],
                "items": members[:ITEMS_PER_GROUP],
            }
        )
    return groups, assumed


# --- What the screens show -------------------------------------------------------------------


def annotate_detail(imp: DataImport) -> DataImport:
    """Attach what ImportDetailSerializer reads: sheets, columns, fields, groups, preview."""
    ssd = _ssd(imp.workspace)
    profile = imp.source_file.profile if imp.source_file else []
    imp.sheets = [{"name": s["name"], "row_count": s["row_count"]} for s in profile]
    sheet = next((s for s in profile if s["name"] == imp.sheet), None)
    imp.columns_detail = [
        {
            "header": c["name"],
            "field_id": imp.columns.get(c["name"], ""),
            "samples": [str(v) for v in c.get("samples", [])[:3]],
        }
        for c in (sheet["columns"] if sheet else [])
    ]
    table = ssd.table_by_id(imp.table_id) if imp.table_id else None
    imp.fields = [
        {
            "id": f.id,
            "label": f.label,
            "type": "money" if f.currency else f.type,
            "required": bool(f.required and f.default is None),
        }
        for f in (importable_fields(table) if table else [])
    ]
    imp.table_choices = [{"id": t.id, "label": t.label} for t in ssd.tables]
    imp.missing_required = missing_required(table, imp.columns) if table else []
    imp.groups, imp.assumptions = group_items(imp, ssd)
    imp.can_run = can_run(imp)
    return imp
