"""The JSONB record store: the only code that writes business records (ADR-08, ADR-12).

Every write validates against the workspace's active SSD, runs in one transaction, and relies
on database constraints rather than check-then-insert for anything another writer could race:

* uniqueness through ``unique_values`` (INSERT ... ON CONFLICT DO NOTHING);
* links through composite foreign keys, so a target deleted mid-write fails the write;
* edits through the record version (optimistic concurrency, ADR-27), with the row locked.

The friendly checks done before writing (does the linked record exist?) only produce better
error messages; the database has the final say.
"""

import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import F, Q, QuerySet
from django.utils import timezone

from apps.audit.log import changes as audit_changes
from apps.audit.log import record as audit_record
from apps.schema_registry.models import SchemaVersion
from apps.schema_registry.ssd import (
    Cardinality,
    DeletePolicy,
    FieldDef,
    LogicalType,
    Relationship,
    Table,
)
from apps.tenancy.models import Workspace

from . import balances, fills, rule_checks
from .computed import computed_values
from .errors import (
    DuplicateValue,
    ImportValidationError,
    InvalidReference,
    RecordExists,
    RecordInUse,
    RecordNotFound,
    RecordValidationError,
    VersionConflict,
)
from .flags import flag_changes
from .models import BusinessRecord, RecordRelationship, UniqueValue
from .schema import ActiveSchema, active_schema
from .values import CleanedValues, clean_values, reference_fields, unique_fields, unique_key

IMPORT_BATCH_SIZE = 1000


@dataclass(frozen=True)
class StoredRecord:
    """A record as the API and engines see it: scalars and links merged, keyed by field ID."""

    id: UUID
    table_id: str
    version: int
    schema_version: int
    values: dict[str, Any]
    created_by_id: int | None
    created_at: datetime
    updated_at: datetime


def _constraint_name(exc: IntegrityError) -> str | None:
    diag = getattr(exc.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None)


class JsonbRecordStore:
    """Workspace-scoped record operations. Build one per request with ``get_record_store``;
    the workspace must come from the resolver, never from client input."""

    def __init__(self, workspace: Workspace):
        self.workspace = workspace
        self._schema: ActiveSchema | None = None

    @property
    def schema(self) -> ActiveSchema:
        if self._schema is None:
            self._schema = active_schema(self.workspace)
        return self._schema

    # Reading

    def queryset(self, table_id: str) -> QuerySet[BusinessRecord]:
        self.schema.table(table_id)
        return BusinessRecord.objects.filter(workspace=self.workspace, table_id=table_id)

    def get(self, table_id: str, record_id: UUID | str) -> StoredRecord:
        row = self._get_row(table_id, record_id)
        return self.hydrate(table_id, [row])[0]

    def hydrate(self, table_id: str, rows: Sequence[BusinessRecord]) -> list[StoredRecord]:
        """Turn rows into StoredRecords, attaching links with one query."""
        table = self.schema.table(table_id)
        ref_fields = {
            self.schema.relationship_by_field[f.id].id: f.id for f in reference_fields(table)
        }
        links: dict[UUID, dict[str, str]] = defaultdict(dict)
        if ref_fields and rows:
            for link in RecordRelationship.objects.filter(
                workspace=self.workspace,
                from_record_id__in=[r.id for r in rows],
                relationship_id__in=list(ref_fields),
            ).values("from_record_id", "relationship_id", "to_record_id"):
                field_id = ref_fields[link["relationship_id"]]
                links[link["from_record_id"]][field_id] = str(link["to_record_id"])
        versions = {self.schema.version.pk: self.schema.version.number}
        missing = {r.schema_version_id for r in rows} - set(versions)
        if missing:
            versions.update(
                SchemaVersion.objects.filter(pk__in=missing).values_list("pk", "number")
            )
        computed = computed_values(self.schema.ssd, self.workspace.pk, table, [r.id for r in rows])
        return [
            self._stored(
                table, row, links[row.id], versions[row.schema_version_id], computed.get(row.id)
            )
            for row in rows
        ]

    @staticmethod
    def _stored(
        table: Table,
        row: BusinessRecord,
        links: dict[str, str],
        schema_number: int,
        computed: dict[str, Any] | None = None,
    ) -> StoredRecord:
        values = {
            f.id: links.get(f.id) if f.type == LogicalType.REFERENCE else row.data.get(f.id)
            for f in table.fields
        }
        # Worked-out fields (ADR-29) are never stored; hydrate computes them.
        values.update(computed or {})
        return StoredRecord(
            id=row.id,
            table_id=row.table_id,
            version=row.version,
            schema_version=schema_number,
            values=values,
            created_by_id=row.created_by_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _get_row(self, table_id: str, record_id: UUID | str, *, lock: bool = False):
        qs = self.queryset(table_id)
        if lock:
            qs = qs.select_for_update()
        try:
            return qs.get(id=record_id)
        except (BusinessRecord.DoesNotExist, DjangoValidationError, ValueError, TypeError):
            raise RecordNotFound() from None

    # Creating

    def create(
        self,
        table_id: str,
        values: dict[str, Any],
        *,
        record_id: UUID | None = None,
        actor=None,
    ) -> StoredRecord:
        table = self.schema.table(table_id)
        cleaned = clean_values(table, values, creating=True)
        if cleaned.errors:
            raise RecordValidationError(details=cleaned.errors)
        self._check_link_targets(cleaned)
        current = {**cleaned.scalars, **{k: str(v) for k, v in cleaned.links.items() if v}}
        filled = fills.apply(
            self.workspace,
            table,
            current,
            sent=set(values) if isinstance(values, dict) else set(),
            changed=None,
            actor=actor,
            ssd=self.schema.ssd,
        )
        sent = set(values) if isinstance(values, dict) else set()
        cleaned.links.update(
            fills.fill_links(
                self.workspace, self.schema.ssd, table, current, sent=sent, changed=None
            )
        )
        self._check_filled(table, filled, {**cleaned.scalars, **filled.values})
        unfilled = {
            f.id: ["This field is required."]
            for f in fills.link_fill_fields(table)
            if f.required and not cleaned.links.get(f.id)
        }
        if unfilled:
            raise RecordValidationError(details=unfilled)
        cleaned.scalars.update(filled.values)

        data = {k: v for k, v in cleaned.scalars.items() if v is not None}
        try:
            with transaction.atomic():
                self._number(table, [data])
                row = BusinessRecord(
                    workspace=self.workspace,
                    table_id=table_id,
                    schema_version=self.schema.version,
                    data=data,
                    created_by=actor,
                    updated_by=actor,
                )
                if record_id is not None:
                    row.id = record_id
                row.save(force_insert=True)
                self._claim_unique_values(table_id, unique_fields(table), [(row.id, data)])
                self._write_links(table, row.id, cleaned.links)
                self._record_changes(table, row.id, filled)
                rule_checks.observe(self.workspace, table, data, filled)
                extra = self._changes_data(filled)
                self._audit("record_created", "Added", table, row, actor, extra or None)
        except IntegrityError as exc:
            raise self._translate(exc, cleaned) from None
        links = {f: str(t) for f, t in cleaned.links.items() if t is not None}
        computed = computed_values(self.schema.ssd, self.workspace.pk, table, [row.id])
        return self._stored(table, row, links, self.schema.version.number, computed.get(row.id))

    def restore(
        self,
        table_id: str,
        record_id: UUID | str,
        data: dict[str, Any],
        links: dict[str, str],
        *,
        created_by_id: int | None = None,
        actor=None,
    ) -> None:
        """Put back a record exactly as it was (undoing a merge, spec section 19).

        Unlike ``create``, nothing is filled in or numbered again: the values, record number
        and links come back as they were (its creation time is now: the database never lets a
        creation time be set). Unique values are claimed again, so a value taken since makes
        the restore fail rather than repeat. Fields the structure no longer has are left
        out."""
        table = self.schema.table(table_id)
        known = {f.id for f in table.fields}
        data = {k: v for k, v in data.items() if k in known}
        try:
            with transaction.atomic():
                row = BusinessRecord(
                    id=UUID(str(record_id)),
                    workspace=self.workspace,
                    table_id=table_id,
                    schema_version=self.schema.version,
                    data=data,
                    created_by_id=created_by_id,
                    updated_by=actor,
                )
                row.save(force_insert=True)
                self._claim_unique_values(table_id, unique_fields(table), [(row.id, data)])
                usable = {
                    f: UUID(str(t))
                    for f, t in links.items()
                    if t and f in self.schema.relationship_by_field and f in known
                }
                self._write_links(table, row.id, usable)
                self._audit("record_created", "Restored", table, row, actor)
        except IntegrityError as exc:
            raise DuplicateValue(details={"record": [DuplicateValue.message]}) from exc

    @staticmethod
    def _check_filled(table: Table, filled: fills.FillResult, values: dict[str, Any]) -> None:
        errors = dict(filled.errors)
        for f in fills.fill_fields(table):
            if f.required and values.get(f.id) is None and f.id not in errors:
                errors[f.id] = ["This field is required."]
        if errors:
            raise RecordValidationError(details=errors)

    def _record_changes(self, table: Table, record_id: UUID, filled: fills.FillResult) -> None:
        flag_changes(self.workspace, table.id, record_id, [c.reason() for c in filled.changes])

    @staticmethod
    def _changes_data(filled: fills.FillResult) -> dict[str, Any]:
        if not filled.changes:
            return {}
        return {
            "changed_by_hand": [
                {"field": c.field.id, "worked_out": str(c.worked_out), "entered": str(c.entered)}
                for c in filled.changes
            ]
        }

    def _number(self, table: Table, datas: list[dict[str, Any]]) -> None:
        """Give each new record its record numbers (ADR-30), in order. Call inside the saving
        transaction: the counter row stays locked until it commits, and rolls back with it."""
        for f in table.fields:
            if f.generated is None or not datas:
                continue
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO generated_numbers (workspace_id, table_id, field_id, last) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT (workspace_id, table_id, field_id) "
                    "DO UPDATE SET last = generated_numbers.last + EXCLUDED.last "
                    "RETURNING last",
                    [self.workspace.pk, table.id, f.id, len(datas)],
                )
                last = cursor.fetchone()[0]
            first = last - len(datas) + 1
            for i, data in enumerate(datas):
                data[f.id] = f.generated.format(first + i)

    def _audit(self, kind: str, verb: str, table, row, actor, data=None) -> None:
        title_field = next((f for f in table.fields if f.display_role == "title"), None)
        title = row.data.get(title_field.id) if title_field else None
        noun = re.sub(r"s$", "", re.sub(r"ies$", "y", table.label)).lower()
        summary = f"{verb} {noun} {title}" if title else f"{verb} a {noun}"
        audit_record(
            self.workspace,
            kind,
            summary,
            actor=actor,
            table_id=table.id,
            record_id=row.id,
            data=data,
        )

    # Editing

    def update(
        self,
        table_id: str,
        record_id: UUID | str,
        values: dict[str, Any],
        *,
        expected_version: int,
        actor=None,
    ) -> StoredRecord:
        table = self.schema.table(table_id)
        cleaned = clean_values(table, values, creating=False)
        try:
            with transaction.atomic():
                before = dict(self._get_row(table.id, record_id).data)
                row, filled = self._update_locked(
                    table, record_id, cleaned, expected_version, actor
                )
                changed = audit_changes(before, row.data)
                if changed or cleaned.links:
                    data = {"changed": changed, **self._changes_data(filled)}
                    self._audit("record_updated", "Edited", table, row, actor, data)
        except IntegrityError as exc:
            raise self._translate(exc, cleaned) from None
        return self.hydrate(table_id, [row])[0]

    def _update_locked(
        self,
        table: Table,
        record_id: UUID | str,
        cleaned: CleanedValues,
        expected_version: int,
        actor,
    ) -> tuple[BusinessRecord, fills.FillResult]:
        table_id = table.id
        row = self._get_row(table_id, record_id, lock=True)
        if row.version != expected_version:
            raise VersionConflict(self.hydrate(table_id, [row])[0])
        if cleaned.errors:
            raise RecordValidationError(details=cleaned.errors)
        self._check_link_targets(cleaned)

        data = dict(row.data)
        for field_id, value in cleaned.scalars.items():
            if value is None:
                data.pop(field_id, None)
            else:
                data[field_id] = value
        filled = self._fill_on_update(table, row, data, cleaned, actor)
        for field_id, value in filled.values.items():
            data[field_id] = value
        changed_unique = [f for f in unique_fields(table) if row.data.get(f.id) != data.get(f.id)]
        if changed_unique:
            UniqueValue.objects.filter(
                workspace=self.workspace,
                record_id=row.id,
                field_id__in=[f.id for f in changed_unique],
            ).delete()
            self._claim_unique_values(table_id, changed_unique, [(row.id, data)])
        self._write_links(table, row.id, cleaned.links, replace=True)
        # A stock count was given: only movements from now on change the worked-out stock.
        # The edit form fills the count with the current worked-out number, so saving it
        # untouched changes nothing, and typing a counted number starts again from it.
        recounted = [f for f in balances.start_fields(table) if f in cleaned.scalars]
        if recounted:
            balances.set_anchors(self.workspace, recounted, [row.id])

        row.data = data
        row.version = row.version + 1
        row.schema_version = self.schema.version
        row.updated_by = actor
        row.save(update_fields=["data", "version", "schema_version", "updated_by", "updated_at"])
        self._record_changes(table, row.id, filled)
        return row, filled

    def _fill_on_update(
        self, table: Table, row: BusinessRecord, data: dict, cleaned: CleanedValues, actor
    ) -> fills.FillResult:
        """Fill in again what an edit changed the inputs of (ADR-32)."""
        if not fills.fill_fields(table) and not fills.link_fill_fields(table):
            return fills.FillResult()
        ref_fields = {
            self.schema.relationship_by_field[f.id].id: f.id for f in reference_fields(table)
        }
        old_links = {
            ref_fields[rel]: str(to)
            for rel, to in RecordRelationship.objects.filter(
                workspace=self.workspace,
                from_record_id=row.id,
                relationship_id__in=list(ref_fields),
            ).values_list("relationship_id", "to_record_id")
        }
        links = dict(old_links)
        for fid, target in cleaned.links.items():
            if target is None:
                links.pop(fid, None)
            else:
                links[fid] = str(target)
        changed = {fid for fid in cleaned.scalars if row.data.get(fid) != data.get(fid)}
        changed |= {fid for fid in cleaned.links if old_links.get(fid) != links.get(fid)}
        refilled = fills.fill_links(
            self.workspace,
            self.schema.ssd,
            table,
            links,
            sent={fid for fid in cleaned.links if old_links.get(fid) != links.get(fid)},
            changed=changed,
        )
        cleaned.links.update(refilled)
        links.update({fid: str(v) for fid, v in refilled.items()})
        # Only values the person actually changed count as typed in: an edit form sends
        # every field, and an untouched price should follow a newly picked product.
        filled = fills.apply(
            self.workspace,
            table,
            {**data, **links},
            sent={fid for fid in cleaned.scalars if row.data.get(fid) != data.get(fid)},
            changed=changed,
            actor=actor,
            ssd=self.schema.ssd,
        )
        if filled.errors:
            raise RecordValidationError(details=filled.errors)
        return filled

    # Deleting

    def delete(
        self,
        table_id: str,
        record_id: UUID | str,
        *,
        expected_version: int | None = None,
        actor=None,
    ) -> list[UUID]:
        """Delete a record, applying each incoming relationship's delete policy.

        Returns the IDs of every record deleted (more than one when a cascade applies).
        Raises RecordInUse if a restrict relationship still has links; nothing is deleted.
        """
        with transaction.atomic():
            row = self._get_row(table_id, record_id, lock=True)
            if expected_version is not None and row.version != expected_version:
                raise VersionConflict(self.hydrate(table_id, [row])[0])
            deleted: list[UUID] = []
            self._delete_row(row, deleted, actor, seen=set())
            extra = {"also_deleted": len(deleted) - 1} if len(deleted) > 1 else {}
            self._audit("record_deleted", "Deleted", self.schema.table(table_id), row, actor, extra)
            return deleted

    def _delete_row(self, row: BusinessRecord, deleted: list[UUID], actor, seen: set) -> None:
        if row.id in seen:
            return
        seen.add(row.id)
        links = list(
            RecordRelationship.objects.select_for_update()
            .filter(workspace=self.workspace, to_record_id=row.id)
            .exclude(from_record_id=row.id)
        )
        by_rel: dict[str, list[RecordRelationship]] = defaultdict(list)
        for link in links:
            by_rel[link.relationship_id].append(link)

        blocking: dict[str, list[str]] = {}
        for rel_id, rel_links in by_rel.items():
            rel = self.schema.relationships_by_id.get(rel_id)
            # Links from a relationship the current schema no longer has are kept safe.
            policy = rel.on_delete if rel is not None else DeletePolicy.RESTRICT
            if policy == DeletePolicy.RESTRICT:
                label = rel.description if rel is not None else rel_id
                blocking[rel_id] = [f"{len(rel_links)} linked record(s): {label}"]
        if blocking:
            raise RecordInUse(details=blocking)

        for rel_id, rel_links in by_rel.items():
            rel = self.schema.relationships_by_id[rel_id]
            source_ids = [link.from_record_id for link in rel_links]
            if rel.on_delete == DeletePolicy.SET_NULL:
                RecordRelationship.objects.filter(pk__in=[link.pk for link in rel_links]).delete()
                BusinessRecord.objects.filter(workspace=self.workspace, id__in=source_ids).update(
                    version=F("version") + 1, updated_by=actor, updated_at=timezone.now()
                )
            elif rel.on_delete == DeletePolicy.CASCADE:
                sources = BusinessRecord.objects.select_for_update().filter(
                    workspace=self.workspace, table_id=rel.from_table, id__in=source_ids
                )
                for source in sources:
                    self._delete_row(source, deleted, actor, seen)

        BusinessRecord.objects.filter(pk=row.pk).delete()
        deleted.append(row.id)

    # Bulk import (Phase 5 activation and the benchmark use this)

    def import_records(
        self,
        table_id: str,
        rows: Sequence[dict[str, Any]],
        *,
        record_ids: Sequence[UUID] | None = None,
        actor=None,
    ) -> list[UUID]:
        """Validate every row, then insert them all in one transaction or none at all."""
        return self.import_tables([(table_id, rows, record_ids)], actor=actor)[0]

    def import_tables(
        self,
        batches: Sequence[tuple[str, Sequence[dict[str, Any]], Sequence[UUID] | None]],
        *,
        actor=None,
        counted_before: Collection[str] = (),
    ) -> list[list[UUID]]:
        """Import several tables at once: all of them in one transaction, or nothing.

        Each batch is ``(table_id, rows, record_ids)``. A link may point at a record in this
        import (any batch, including its own table) or one that already exists, so the
        order of the batches doesn't matter and self-links work. Activation uses this.
        Raises ImportValidationError, naming the table, for the first batch with bad rows.

        ``counted_before``: starting fields (stock counts) whose imported numbers were taken
        before the movements in this import, such as an opening stock (ADR-34): movements
        imported with them count. Other imported counts already include them (ADR-29).
        """
        started = timezone.now() - timedelta(microseconds=1)
        planned_ids: list[list[UUID]] = []
        incoming: dict[str, set[UUID]] = defaultdict(set)
        for table_id, rows, record_ids in batches:
            if record_ids is not None and len(record_ids) != len(rows):
                raise ValueError("record_ids must match rows one to one")
            ids = list(record_ids) if record_ids is not None else [uuid4() for _ in rows]
            planned_ids.append(ids)
            incoming[table_id].update(ids)

        validated = [
            (self.schema.table(table_id), self._validate_import(table_id, rows, incoming))
            for table_id, rows, _ids in batches
        ]

        try:
            with transaction.atomic():
                all_records: list[list[BusinessRecord]] = []
                for (table, cleaned_rows), ids in zip(validated, planned_ids, strict=True):
                    datas = [
                        {k: v for k, v in cleaned.scalars.items() if v is not None}
                        for cleaned in cleaned_rows
                    ]
                    self._number(table, datas)
                    records = [
                        BusinessRecord(
                            id=ids[i],
                            workspace=self.workspace,
                            table_id=table.id,
                            schema_version=self.schema.version,
                            data=data,
                            created_by=actor,
                            updated_by=actor,
                        )
                        for i, data in enumerate(datas)
                    ]
                    BusinessRecord.objects.bulk_create(records, batch_size=IMPORT_BATCH_SIZE)
                    all_records.append(records)
                for (table, _cleaned), records in zip(validated, all_records, strict=True):
                    index_of = {r.id: i for i, r in enumerate(records)}
                    try:
                        self._claim_unique_values(
                            table.id, unique_fields(table), [(r.id, r.data) for r in records]
                        )
                    except DuplicateValue as exc:
                        raise ImportValidationError(
                            {
                                index_of[rid]: {fid: [DuplicateValue.message]}
                                for rid, fid in exc.conflicts
                            },
                            table_id=table.id,
                        ) from None
                links = [
                    self._link(table.id, records[i].id, self.schema.relationship_by_field[fid], t)
                    for (table, cleaned_rows), records in zip(validated, all_records, strict=True)
                    for i, cleaned in enumerate(cleaned_rows)
                    for fid, t in cleaned.links.items()
                    if t is not None
                ]
                RecordRelationship.objects.bulk_create(links, batch_size=IMPORT_BATCH_SIZE)
                self._fill_import(validated, all_records)
                # Imported stock counts are counts as of now: movements in the same import
                # are already reflected in them (ADR-29).
                for (table, _cleaned), records in zip(validated, all_records, strict=True):
                    starts = balances.start_fields(table)
                    ids = [r.id for r in records]
                    balances.set_anchors(self.workspace, starts - set(counted_before), ids)
                    balances.set_anchors(
                        self.workspace, starts & set(counted_before), ids, at=started
                    )
        except IntegrityError as exc:
            name = _constraint_name(exc)
            if name == "business_records_pkey":
                raise RecordExists() from None
            if name == "record_link_to_record":
                raise InvalidReference(
                    "A linked record was deleted during the import. Nothing was imported."
                ) from None
            if name == "record_link_one_to_one":
                raise DuplicateValue(
                    "Two records link to the same record where only one may."
                ) from None
            raise
        return planned_ids

    def _fill_import(self, validated: list[tuple[Table, list[CleanedValues]]], all_records) -> None:
        """Fill in values imported rows left blank (ADR-32), once every record and link of
        the import is in place (inside its transaction). Values in the file are kept: they
        are what was charged at the time. Two passes, so a value can read one filled in
        on another table."""
        if not any(fills.fill_fields(table) for table, _rows in validated):
            return
        for _ in range(2):
            for (table, cleaned_rows), records in zip(validated, all_records, strict=True):
                fields = fills.fill_fields(table)
                if not fields:
                    continue
                changed = []
                for cleaned, record in zip(cleaned_rows, records, strict=True):
                    if all(record.data.get(f.id) is not None for f in fields):
                        continue
                    current = {
                        **record.data,
                        **{k: str(v) for k, v in cleaned.links.items() if v},
                    }
                    worked = fills.work_out(self.workspace, table, current, ssd=self.schema.ssd)
                    new = {
                        fid: v
                        for fid, v in worked.items()
                        if v is not None and record.data.get(fid) is None
                    }
                    if new:
                        record.data = {**record.data, **new}
                        record.version += 1
                        changed.append(record)
                if changed:
                    BusinessRecord.objects.bulk_update(
                        changed, ["data", "version"], batch_size=IMPORT_BATCH_SIZE
                    )
        for table, records in zip((t for t, _ in validated), all_records, strict=True):
            missing = {
                i: {f.id: ["This field is required."]}
                for i, record in enumerate(records)
                for f in fills.fill_fields(table)
                if f.required and record.data.get(f.id) is None
            }
            if missing:
                raise ImportValidationError(missing, table_id=table.id)

    def _validate_import(
        self,
        table_id: str,
        rows: Sequence[dict[str, Any]],
        incoming: dict[str, set[UUID]],
    ) -> list[CleanedValues]:
        """Clean every row; raise ImportValidationError listing each bad row's problems.

        ``incoming`` holds, per table, the IDs of records arriving in the same import.
        """
        table = self.schema.table(table_id)
        row_errors: dict[int, dict[str, list[str]]] = {}
        cleaned_rows: list[CleanedValues] = []
        for i, values in enumerate(rows):
            cleaned = clean_values(table, values, creating=True)
            if cleaned.errors:
                row_errors[i] = cleaned.errors
            cleaned_rows.append(cleaned)

        # Duplicates inside the batch itself.
        for f in unique_fields(table):
            first_seen: dict[str, int] = {}
            for i, cleaned in enumerate(cleaned_rows):
                value = cleaned.scalars.get(f.id)
                if value is None:
                    continue
                key = unique_key(f, value)
                if key in first_seen:
                    row_errors.setdefault(i, {}).setdefault(f.id, []).append(
                        f"Same value as row {first_seen[key]}."
                    )
                else:
                    first_seen[key] = i

        # Links to records that don't exist (in this workspace and the right table) and
        # aren't part of this import.
        for f in reference_fields(table):
            rel = self.schema.relationship_by_field[f.id]
            arriving = incoming.get(rel.to_table, set())
            targets = {
                c.links[f.id] for c in cleaned_rows if c.links.get(f.id) and c.links[f.id]
            } - arriving
            existing = self._existing_ids(rel.to_table, targets) | arriving
            for i, cleaned in enumerate(cleaned_rows):
                target = cleaned.links.get(f.id)
                if target is not None and target not in existing:
                    row_errors.setdefault(i, {}).setdefault(f.id, []).append(
                        InvalidReference.message
                    )
        if row_errors:
            raise ImportValidationError(row_errors, table_id=table_id)
        return cleaned_rows

    # Internals

    def _existing_ids(self, table_id: str, ids: Iterable[UUID]) -> set[UUID]:
        ids = list(ids)
        found: set[UUID] = set()
        for start in range(0, len(ids), 5000):
            found.update(
                BusinessRecord.objects.filter(
                    workspace=self.workspace, table_id=table_id, id__in=ids[start : start + 5000]
                ).values_list("id", flat=True)
            )
        return found

    def _missing_link_targets(self, cleaned: CleanedValues) -> dict[str, list[str]]:
        """Reference fields whose target isn't a record of the right table in this workspace,
        checked with one query."""
        wanted = {
            field_id: (self.schema.relationship_by_field[field_id].to_table, target)
            for field_id, target in cleaned.links.items()
            if target is not None
        }
        if not wanted:
            return {}
        match = Q()
        for to_table, target in wanted.values():
            match |= Q(table_id=to_table, id=target)
        found = set(
            BusinessRecord.objects.filter(match, workspace=self.workspace).values_list(
                "table_id", "id"
            )
        )
        return {f: [InvalidReference.message] for f, key in wanted.items() if key not in found}

    def _check_link_targets(self, cleaned: CleanedValues) -> None:
        missing = self._missing_link_targets(cleaned)
        if missing:
            raise InvalidReference(details=missing)

    def _translate(self, exc: IntegrityError, cleaned: CleanedValues) -> Exception:
        """Turn a constraint violation from a concurrent writer into a store error."""
        name = _constraint_name(exc)
        if name == "business_records_pkey":
            return RecordExists()
        if name == "record_link_to_record":
            # A linked record was deleted after the friendly check; say which one.
            return InvalidReference(details=self._missing_link_targets(cleaned) or None)
        if name == "record_link_one_to_one":
            fields = [f for f, t in cleaned.links.items() if t is not None]
            return DuplicateValue(
                details={f: ["Another record already links to this one."] for f in fields}
            )
        return exc

    def _link(
        self, from_table: str, from_id: UUID, rel: Relationship, to_id: UUID
    ) -> RecordRelationship:
        return RecordRelationship(
            workspace=self.workspace,
            relationship_id=rel.id,
            from_table_id=from_table,
            from_record_id=from_id,
            to_table_id=rel.to_table,
            to_record_id=to_id,
            one_to_one=rel.cardinality == Cardinality.ONE_TO_ONE,
        )

    def _write_links(
        self,
        table: Table,
        record_id: UUID,
        links: dict[str, UUID | None],
        *,
        replace: bool = False,
    ) -> None:
        """Write a record's links. Constraint violations propagate to ``_translate``."""
        rels = {f: self.schema.relationship_by_field[f] for f in links}
        if replace and rels:
            RecordRelationship.objects.filter(
                workspace=self.workspace,
                from_record_id=record_id,
                relationship_id__in=[r.id for r in rels.values()],
            ).delete()
        new = [
            self._link(table.id, record_id, rels[f], target)
            for f, target in links.items()
            if target is not None
        ]
        if new:
            RecordRelationship.objects.bulk_create(new)

    def _claim_unique_values(
        self,
        table_id: str,
        fields: list[FieldDef],
        records: list[tuple[UUID, dict[str, Any]]],
    ) -> None:
        """Insert unique-value rows; raise DuplicateValue naming every value already taken.

        ON CONFLICT DO NOTHING waits for any concurrent transaction holding the same value
        and then sees its outcome, so two writers racing for one value can't both win.
        """
        wanted: list[tuple[str, str, UUID]] = []
        for f in fields:
            for rid, data in records:
                value = data.get(f.id)
                if value is not None:
                    wanted.append((f.id, unique_key(f, value), rid))
        if not wanted:
            return
        claimed: set[tuple[UUID, str]] = set()
        with connection.cursor() as cursor:
            for start in range(0, len(wanted), 5000):
                chunk = wanted[start : start + 5000]
                cursor.execute(
                    """
                    INSERT INTO unique_values
                        (workspace_id, table_id, field_id, value_key, record_id)
                    SELECT %s, %s, item.field_id, item.value_key, item.record_id
                    FROM unnest(%s::text[], %s::text[], %s::uuid[])
                        AS item(field_id, value_key, record_id)
                    ON CONFLICT DO NOTHING
                    RETURNING record_id, field_id
                    """,
                    [
                        self.workspace.pk,
                        table_id,
                        [w[0] for w in chunk],
                        [w[1] for w in chunk],
                        [w[2] for w in chunk],
                    ],
                )
                claimed.update((rid, fid) for rid, fid in cursor.fetchall())
        conflicts = [(rid, fid) for fid, _key, rid in wanted if (rid, fid) not in claimed]
        if conflicts:
            exc = DuplicateValue(details={fid: [DuplicateValue.message] for _rid, fid in conflicts})
            exc.conflicts = conflicts
            raise exc


def get_record_store(workspace: Workspace) -> JsonbRecordStore:
    """The storage adapter for a workspace, chosen by the Workspace Registry (ADR-12).

    Only the shared JSONB backend exists today; a per-workspace physical backend (ADR-09)
    would be returned here without the API changing.
    """
    if workspace.storage_backend != "shared_jsonb":  # pragma: no cover
        raise NotImplementedError(f"Unknown storage backend {workspace.storage_backend!r}")
    return JsonbRecordStore(workspace)
