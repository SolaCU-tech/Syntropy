"""Adding a ledger page and reading it."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.ai.providers import ProviderError
from apps.storage.errors import StorageError
from apps.storage.schema import active_schema

from . import images
from .models import LedgerPage

logger = logging.getLogger("syntropy.ledgers")


def add_page(
    workspace, user, uploaded, *, table_id: str = "", can_see=None, batch=None
) -> LedgerPage:
    """Store a photo of a ledger page and queue its reading."""
    ssd = _ssd(workspace)  # None during setup: the page then becomes a setup file
    if table_id and ssd is None:
        raise ValidationError({"table": ["Choose one of your tables."]})
    if table_id:
        table = ssd.table_by_id(table_id)
        if table is None or (can_see is not None and not can_see(table_id)):
            raise ValidationError({"table": ["Choose one of your tables."]})
    photo = images.prepare(uploaded.read())
    existing = LedgerPage.objects.filter(workspace=workspace, sha256=photo.sha256).first()
    if existing is not None:
        raise ValidationError({"image": [f"You've already added this photo ({existing.name})."]})
    page_id = uuid.uuid4()
    key = images.store(workspace, page_id, photo)
    page = LedgerPage.objects.create(
        id=page_id,
        workspace=workspace,
        uploaded_by=user,
        name=(uploaded.name or "Ledger page")[:255],
        storage_key=key,
        sha256=photo.sha256,
        width=photo.width,
        height=photo.height,
        table_id=table_id,
        batch=batch,
    )
    from .tasks import read_ledger_page

    transaction.on_commit(lambda: read_ledger_page.delay(str(workspace.id), str(page.id)))
    return page


def read(page: LedgerPage) -> LedgerPage:
    from .reading import read_page

    try:
        page.reading = read_page(page)
        page.status = LedgerPage.Status.READY
        page.error = ""
    except ProviderError as exc:
        logger.warning("Ledger page not read", extra={"error_code": exc.code})
        page.status = LedgerPage.Status.FAILED
        page.error = str(exc)[:300]
    page.save(update_fields=["reading", "status", "error", "updated_at"])
    return page


def _ssd(workspace):
    """The workspace's structure, or None while it is being set up (no tables yet)."""
    try:
        return active_schema(workspace).ssd
    except StorageError:
        return None


def for_setup(page: LedgerPage) -> bool:
    """A page added before the workspace has tables is used as a file for its setup."""
    return _ssd(page.workspace) is None


ACCEPTED = "checked"  # a flagged cell the person has looked at and confirmed or corrected


def _open_flags(reading: dict[str, Any]) -> int:
    return sum(
        1
        for row in reading["rows"]
        for c in row["cells"].values()
        if c["flags"] and not c.get(ACCEPTED)
    ) + sum(1 for row in reading["rows"] if row["flags"] and not row.get(ACCEPTED))


def edit_page(page: LedgerPage, change: dict[str, Any]) -> LedgerPage:
    """The person's corrections (step 4). A changed or re-sent cell counts as checked."""
    from .reading import Col, check_cell_value

    if page.status != LedgerPage.Status.READY or not page.reading:
        raise ValidationError({"non_field": ["This page can't be changed now."]})
    reading = page.reading
    ssd = _ssd(page.workspace)
    if "table" in change:
        table = ssd.table_by_id(change["table"]) if change["table"] and ssd else None
        if change["table"] and table is None:
            raise ValidationError({"table": ["Choose one of your tables."]})
        reading["table"] = table.id if table is not None else None
        if table is None or any(
            c["field"] and table.field_by_id(c["field"]) is None for c in reading["columns"]
        ):
            for c in reading["columns"]:
                c["field"] = None
    table = ssd.table_by_id(reading["table"]) if ssd and reading.get("table") else None
    if "columns" in change:
        keys = {c["key"] for c in reading["columns"]}
        for key, fid in change["columns"].items():
            if key not in keys:
                raise ValidationError({"columns": [f"There's no column {key}."]})
            if fid and (table is None or table.field_by_id(fid) is None):
                raise ValidationError({"columns": ["Choose a field of the table."]})
        final = [
            change["columns"].get(c["key"], c["field"])
            if c["key"] in change["columns"]
            else c["field"]
            for c in reading["columns"]
        ]
        chosen = [f for f in final if f]
        if len(chosen) != len(set(chosen)):
            raise ValidationError({"columns": ["Two columns can't fill one field."]})
        for c, fid in zip(reading["columns"], final, strict=True):
            c["field"] = fid or None
    cols = {
        c["key"]: Col(
            c["key"],
            c["heading"],
            field := table.field_by_id(c["field"]) if table and c["field"] else None,
            c.get("read_kind") if field is None else None,
        )
        for c in reading["columns"]
    }
    for c in reading["columns"]:
        c["kind"] = cols[c["key"]].kind
    for edit in change.get("cells", []):
        if edit["row"] >= len(reading["rows"]) or edit["column"] not in cols:
            raise ValidationError({"cells": ["There's no such cell."]})
        cell = reading["rows"][edit["row"]]["cells"][edit["column"]]
        value = (edit["value"] or "").strip()
        if value != (cell["value"] or ""):
            checked, problem = check_cell_value(cols[edit["column"]], value)
            if problem:
                raise ValidationError({"cells": [problem]})
            cell["value"] = checked
            cell["edited"] = True
        cell[ACCEPTED] = True
        reading["rows"][edit["row"]][ACCEPTED] = True
    for index in sorted(set(change.get("remove_rows", [])), reverse=True):
        if index < len(reading["rows"]):
            reading["rows"].pop(index)
    if change.get("add_row"):
        reading["rows"].append(
            {
                "cells": {
                    key: {
                        "text": "",
                        "value": None,
                        "sure": 1.0,
                        "box": None,
                        "flags": [],
                        "notes": [],
                    }
                    for key in cols
                },
                "flags": [],
                "added": True,
            }
        )
    reading["flagged"] = _open_flags(reading)
    page.reading = reading
    page.save(update_fields=["reading", "updated_at"])
    return page


def _csv(page: LedgerPage, table, more: list[LedgerPage] = ()) -> tuple[list[str], bytes]:
    """The checked rows as a CSV: one column per ledger column, choices as their labels.
    Pages in ``more`` have the same columns; their rows follow, page by page."""
    import csv
    import io

    reading = page.reading
    headings: list[str] = []
    for c in reading["columns"]:
        name, n = c["heading"] or c["key"], 2
        while name in headings:
            name, n = f"{c['heading']} ({n})", n + 1
        headings.append(name)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headings)
    rows = [(p.reading, row) for p in [page, *more] for row in p.reading["rows"]]
    for this, row in rows:
        values = []
        for c in this["columns"]:
            value = row["cells"][c["key"]]["value"]
            field = table.field_by_id(c["field"]) if table and c["field"] else None
            if value and field is not None and field.options:
                option = next((o for o in field.options if o.key == value), None)
                value = option.label if option else value
            values.append(value or "")
        writer.writerow(values)
    return headings, out.getvalue().encode("utf-8")


def _ready_to_save(page: LedgerPage) -> None:
    if page.status != LedgerPage.Status.READY or not page.reading:
        raise ValidationError({"non_field": ["This page isn't ready to import."]})
    if _open_flags(page.reading):
        raise ValidationError(
            {"non_field": ["Check the highlighted cells first: confirm or correct each one."]}
        )
    if not page.reading["rows"]:
        raise ValidationError({"non_field": ["This page has no rows."]})


def _file_name(page: LedgerPage) -> str:
    stem = page.name.rsplit(".", 1)[0][:80] or "page"
    return f"Ledger page {stem} {page.created_at:%Y-%m-%d %H%M}.csv"


def to_import(page: LedgerPage, user) -> LedgerPage:
    """A checked page becomes an import of its rows, with the table and columns chosen here;
    the import screen then does what it does for a spreadsheet (links, new records, checks).

    During setup (no tables yet) it becomes one of the setup's files instead, read by the
    design like a spreadsheet and imported when the workspace starts."""
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.utils import timezone

    from apps.ingestion.imports import change_import, create_import

    _ready_to_save(page)
    ssd = _ssd(page.workspace)
    if ssd is None:
        return to_setup_file(page, user)
    reading = page.reading
    if not reading.get("table"):
        raise ValidationError({"table": ["Choose the table these rows go into."]})
    table = ssd.table_by_id(reading["table"])
    headings, data = _csv(page, table)
    upload = SimpleUploadedFile(_file_name(page), data, content_type="text/csv")
    with transaction.atomic():
        imp = create_import(page.workspace, user, upload)
        columns = {headings[i]: c["field"] for i, c in enumerate(reading["columns"]) if c["field"]}
        imp = change_import(imp, {"table_id": table.id, "columns": columns})
        page.data_import = imp
        page.status = LedgerPage.Status.SAVED
        page.saved_at = timezone.now()
        page.save(update_fields=["data_import", "status", "saved_at", "updated_at"])
    return page


def to_setup_file(page: LedgerPage, user) -> LedgerPage:
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.utils import timezone

    from apps.ingestion.models import SourceFile
    from apps.ingestion.uploads import store_upload

    _ready_to_save(page)
    _, data = _csv(page, None)
    upload = SimpleUploadedFile(_file_name(page), data, content_type="text/csv")
    with transaction.atomic():
        source = store_upload(page.workspace, user, upload, purpose=SourceFile.Purpose.ONBOARDING)
        page.source_file = source
        page.status = LedgerPage.Status.SAVED
        page.saved_at = timezone.now()
        page.save(update_fields=["source_file", "status", "saved_at", "updated_at"])
    return page


# --- Batches: photos added together (two reviews: the photos, then the data) ---------------


def _headings(page: LedgerPage) -> tuple[str, ...]:
    return tuple((c["heading"] or c["key"]).strip().lower() for c in page.reading["columns"])


def batch_pages(workspace, batch) -> list[LedgerPage]:
    return list(
        LedgerPage.objects.filter(workspace=workspace, batch=batch).order_by("created_at", "name")
    )


def batch_summary(workspace, batch, pages: list[LedgerPage]) -> dict[str, Any]:
    """What the photo review shows: every page's state and only what was flagged."""
    ssd = _ssd(workspace)
    read = [p for p in pages if p.reading and p.status in (p.Status.READY, p.Status.SAVED)]
    items: list[dict[str, Any]] = []
    for p in read:
        if p.status != p.Status.READY:
            continue
        heads = {c["key"]: c for c in p.reading["columns"]}
        for i, row in enumerate(p.reading["rows"]):
            base = {"page": p.id, "page_name": p.name, "row": i}
            if row["flags"] and not row.get(ACCEPTED):
                cells = {heads[k]["heading"]: c["text"] or "" for k, c in row["cells"].items()}
                boxes = [c["box"] for c in row["cells"].values() if c.get("box")]
                box = (
                    [
                        min(b[0] for b in boxes),
                        min(b[1] for b in boxes),
                        max(b[2] for b in boxes),
                        max(b[3] for b in boxes),
                    ]
                    if boxes
                    else None
                )
                items.append(
                    {
                        **base,
                        "column": None,
                        "heading": "",
                        "kind": "row",
                        "text": "",
                        "value": None,
                        "second": None,
                        "flags": row["flags"],
                        "notes": [],
                        "box": box,
                        "cells": cells,
                    }
                )
            for key, cell in row["cells"].items():
                if cell["flags"] and not cell.get(ACCEPTED):
                    items.append(
                        {
                            **base,
                            "column": key,
                            "heading": heads[key]["heading"],
                            "kind": heads[key]["kind"],
                            "text": cell["text"] or "",
                            "value": cell["value"],
                            "second": cell.get("second"),
                            "flags": cell["flags"],
                            "notes": cell.get("notes") or [],
                            "box": cell.get("box"),
                            "cells": {},
                        }
                    )
    tables = [p.reading.get("table") for p in read if p.reading.get("table")]
    table = max(set(tables), key=tables.count) if tables else None
    columns: dict[str, dict[str, Any]] = {}
    for p in read:
        for c in p.reading["columns"]:
            key = (c["heading"] or c["key"]).strip()
            columns.setdefault(
                key.lower(), {"heading": key, "field": c["field"], "kind": c["kind"]}
            )
    waiting = sum(1 for p in pages if p.status == p.Status.READING)
    flagged = sum(_open_flags(p.reading) for p in read if p.status == p.Status.READY)
    saved = bool(pages) and all(p.status in (p.Status.SAVED, p.Status.FAILED) for p in pages)
    return {
        "batch": batch,
        "for_setup": ssd is None,
        "pages": [
            {
                "id": p.id,
                "name": p.name,
                "status": p.status,
                "error": p.error,
                "width": p.width,
                "height": p.height,
                "rows": len(p.reading["rows"]) if p.reading else 0,
                "flagged": _open_flags(p.reading) if p.reading else 0,
            }
            for p in pages
        ],
        "reading": waiting,
        "flagged": flagged,
        "items": items,
        "table": table if ssd is not None else None,
        "columns": list(columns.values()),
        "ready": bool(read) and waiting == 0 and flagged == 0 and not saved,
        "saved": saved,
        "source_files": sorted({p.source_file_id for p in pages if p.source_file_id}, key=str),
        "imports": sorted({p.data_import_id for p in pages if p.data_import_id}, key=str),
    }


def edit_batch(pages: list[LedgerPage], change: dict[str, Any]) -> None:
    """The photo review's answers, passed on to each page."""
    by_id = {p.id: p for p in pages}
    edits: dict[Any, dict[str, Any]] = {}

    def page_of(item) -> LedgerPage:
        page = by_id.get(item["page"])
        if page is None:
            raise ValidationError({"non_field": ["That page isn't in this batch."]})
        return page

    for cell in change.get("cells", []):
        page = page_of(cell)
        edits.setdefault(page.id, {}).setdefault("cells", []).append(
            {"row": cell["row"], "column": cell["column"], "value": cell["value"]}
        )
    for row in change.get("keep_rows", []):
        page = page_of(row)
        if page.reading and row["row"] < len(page.reading["rows"]):
            page.reading["rows"][row["row"]][ACCEPTED] = True
            edits.setdefault(page.id, {})
    for row in change.get("remove_rows", []):
        page = page_of(row)
        edits.setdefault(page.id, {}).setdefault("remove_rows", []).append(row["row"])
    ready = [p for p in pages if p.status == LedgerPage.Status.READY and p.reading]
    if "table" in change:
        for p in ready:
            edits.setdefault(p.id, {})["table"] = change["table"]
    if "columns" in change:
        wanted = {h.strip().lower(): f for h, f in change["columns"].items()}
        for p in ready:
            mine = {
                c["key"]: wanted[(c["heading"] or c["key"]).strip().lower()]
                for c in p.reading["columns"]
                if (c["heading"] or c["key"]).strip().lower() in wanted
            }
            if mine:
                edits.setdefault(p.id, {})["columns"] = mine
    with transaction.atomic():
        for page_id, edit in edits.items():
            edit_page(by_id[page_id], edit)


def continue_batch(workspace, user, pages: list[LedgerPage]) -> list[LedgerPage]:
    """Send a reviewed batch on to the data review: pages with the same columns become one
    setup file (during setup) or one import of the chosen table (after it)."""
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.utils import timezone

    from apps.ingestion.imports import change_import, create_import
    from apps.ingestion.models import SourceFile
    from apps.ingestion.uploads import store_upload

    if any(p.status == LedgerPage.Status.READING for p in pages):
        raise ValidationError({"non_field": ["Some pages are still being read."]})
    ready = [p for p in pages if p.status == LedgerPage.Status.READY]
    if not ready:
        raise ValidationError({"non_field": ["There's nothing left to send on."]})
    for p in ready:
        _ready_to_save(p)
    ssd = _ssd(workspace)
    groups: dict[tuple, list[LedgerPage]] = {}
    for p in ready:
        groups.setdefault(_headings(p), []).append(p)
    now = timezone.now()
    with transaction.atomic():
        for group in groups.values():
            first, more = group[0], group[1:]
            name = (
                _file_name(first)
                if not more
                else f"Ledger photos {first.created_at:%Y-%m-%d %H%M} ({len(group)} pages).csv"
            )
            if ssd is None:
                _, data = _csv(first, None, more)
                upload = SimpleUploadedFile(name, data, content_type="text/csv")
                source = store_upload(
                    workspace, user, upload, purpose=SourceFile.Purpose.ONBOARDING
                )
                for p in group:
                    p.source_file = source
            else:
                table_id = first.reading.get("table")
                if not table_id or any(p.reading.get("table") != table_id for p in group):
                    raise ValidationError({"table": ["Choose the table these rows go into."]})
                table = ssd.table_by_id(table_id)
                headings, data = _csv(first, table, more)
                upload = SimpleUploadedFile(name, data, content_type="text/csv")
                imp = create_import(workspace, user, upload)
                columns = {
                    headings[i]: c["field"]
                    for i, c in enumerate(first.reading["columns"])
                    if c["field"]
                }
                imp = change_import(imp, {"table_id": table.id, "columns": columns})
                for p in group:
                    p.data_import = imp
            for p in group:
                p.status = LedgerPage.Status.SAVED
                p.saved_at = now
                p.save(
                    update_fields=["source_file", "data_import", "status", "saved_at", "updated_at"]
                )
    return pages
