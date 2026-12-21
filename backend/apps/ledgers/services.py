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


def add_page(workspace, user, uploaded, *, table_id: str = "", can_see=None) -> LedgerPage:
    """Store a photo of a ledger page and queue its reading."""
    try:
        ssd = active_schema(workspace).ssd
    except StorageError:
        raise ValidationError(
            {"image": ["Set up the workspace before adding ledger pages."]}
        ) from None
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
    ssd = active_schema(page.workspace).ssd
    if "table" in change:
        table = ssd.table_by_id(change["table"]) if change["table"] else None
        if change["table"] and table is None:
            raise ValidationError({"table": ["Choose one of your tables."]})
        reading["table"] = table.id if table is not None else None
        if table is None or any(
            c["field"] and table.field_by_id(c["field"]) is None for c in reading["columns"]
        ):
            for c in reading["columns"]:
                c["field"] = None
    table = ssd.table_by_id(reading["table"]) if reading.get("table") else None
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
            c["key"], c["heading"], table.field_by_id(c["field"]) if table and c["field"] else None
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


def to_import(page: LedgerPage, user) -> LedgerPage:
    """A checked page becomes an import of its rows, with the table and columns chosen here;
    the import screen then does what it does for a spreadsheet (links, new records, checks)."""
    import csv
    import io

    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.utils import timezone

    from apps.ingestion.imports import change_import, create_import

    if page.status != LedgerPage.Status.READY or not page.reading:
        raise ValidationError({"non_field": ["This page isn't ready to import."]})
    reading = page.reading
    if _open_flags(reading):
        raise ValidationError(
            {"non_field": ["Check the highlighted cells first: confirm or correct each one."]}
        )
    if not reading.get("table"):
        raise ValidationError({"table": ["Choose the table these rows go into."]})
    if not reading["rows"]:
        raise ValidationError({"non_field": ["This page has no rows."]})
    ssd = active_schema(page.workspace).ssd
    table = ssd.table_by_id(reading["table"])
    headings: list[str] = []
    for c in reading["columns"]:
        name, n = c["heading"] or c["key"], 2
        while name in headings:
            name, n = f"{c['heading']} ({n})", n + 1
        headings.append(name)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headings)
    for row in reading["rows"]:
        values = []
        for c in reading["columns"]:
            value = row["cells"][c["key"]]["value"]
            field = table.field_by_id(c["field"]) if table and c["field"] else None
            if value and field is not None and field.options:
                option = next((o for o in field.options if o.key == value), None)
                value = option.label if option else value
            values.append(value or "")
        writer.writerow(values)
    stem = page.name.rsplit(".", 1)[0][:80] or "page"
    upload = SimpleUploadedFile(
        f"Ledger page {stem} {page.created_at:%Y-%m-%d %H%M}.csv",
        out.getvalue().encode("utf-8"),
        content_type="text/csv",
    )
    with transaction.atomic():
        imp = create_import(page.workspace, user, upload)
        columns = {headings[i]: c["field"] for i, c in enumerate(reading["columns"]) if c["field"]}
        imp = change_import(imp, {"table_id": table.id, "columns": columns})
        page.data_import = imp
        page.status = LedgerPage.Status.SAVED
        page.saved_at = timezone.now()
        page.save(update_fields=["data_import", "status", "saved_at", "updated_at"])
    return page
