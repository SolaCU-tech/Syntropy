"""A table's records as CSV, with the same filter, search and order as the table screen."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator, Sequence
from typing import Any
from uuid import UUID

from django.conf import settings

from apps.schema_registry.ssd.models import LogicalType, Table
from apps.storage.models import BusinessRecord
from apps.storage.store import JsonbRecordStore

from .cells import field_cell

BATCH = 500
# Excel on Windows reads a CSV as UTF-8 (₦, accents) only when it starts with this mark.
BOM = "\ufeff"


class TooManyRows(Exception):
    def __init__(self, count: int, limit: int) -> None:
        super().__init__(count, limit)
        self.count = count
        self.limit = limit


def max_rows() -> int:
    return int(getattr(settings, "EXPORT_MAX_ROWS", 100_000))


def record_ids(qs) -> list[UUID]:
    """The IDs in order, refused above the export limit before anything is written."""
    limit = max_rows()
    ids = list(qs.values_list("id", flat=True)[: limit + 1])
    if len(ids) > limit:
        raise TooManyRows(qs.count(), limit)
    return ids


def _line(row: Sequence[str]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerow(row)
    return buffer.getvalue()


def _titles(store: JsonbRecordStore, table: Table, records) -> dict[str, str]:
    """Names of the records these records link to, one query per linked table."""
    wanted: dict[str, set[str]] = {}
    for f in table.fields:
        if f.type != LogicalType.REFERENCE:
            continue
        rel = store.schema.relationship_by_field.get(f.id)
        if rel is None:
            continue
        ids = {str(r.values.get(f.id)) for r in records if r.values.get(f.id)}
        if ids:
            wanted.setdefault(rel.to_table, set()).update(ids)
    titles: dict[str, str] = {}
    for table_id, ids in wanted.items():
        target = store.schema.ssd.table_by_id(table_id)
        title = (
            next((f.id for f in target.fields if f.display_role == "title"), None)
            if target
            else None
        )
        if title is None:
            continue
        for rid, data in BusinessRecord.objects.filter(
            workspace=store.workspace, table_id=table_id, id__in=list(ids)
        ).values_list("id", "data"):
            name = (data or {}).get(title)
            if name not in (None, ""):
                titles[str(rid)] = str(name)
    return titles


def table_csv(store: JsonbRecordStore, table: Table, ids: list[UUID]) -> Iterator[str]:
    """CSV text, a batch of records at a time, in the order of ``ids``."""
    tz = store.workspace.timezone
    fields = list(table.fields)
    yield BOM + _line([f.label for f in fields])
    for start in range(0, len(ids), BATCH):
        chunk = ids[start : start + BATCH]
        rows = {r.id: r for r in store.queryset(table.id).filter(id__in=chunk)}
        records = store.hydrate(table.id, [rows[i] for i in chunk if i in rows])
        titles = _titles(store, table, records)
        out = io.StringIO()
        writer = csv.writer(out)
        for r in records:
            writer.writerow(
                [field_cell(f, r.values.get(f.id), tz=tz, titles=titles) for f in fields]
            )
        yield out.getvalue()


def rows_csv(columns: list[dict[str, Any]], cells: Iterator[list[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([c["label"] for c in columns])
    for row in cells:
        writer.writerow(row)
    return BOM + out.getvalue()
