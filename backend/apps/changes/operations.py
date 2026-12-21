"""The operations a change proposal can carry, and how each is applied and undone.

Structure operations only add (spec section 19, "additive changes only at first"): a field,
a choice, a table or a link. Existing records are never rewritten by them; a new field or
link may be filled in on records the proposal names (``fill``), which undo takes back out.
The two conversions (text to choices, text to a link) rewrite a field's values in bulk and
keep the original text, so undo puts back exactly what was there (``convert.py``).
``set_values`` is a data fix: each change names the value it expects to replace, so a value
someone edited since the suggestion was made is left alone.

New tables, fields, links and choices get their IDs when the proposal is made, so the
preview, the published version and undo all talk about the same things.
"""

from __future__ import annotations

import copy
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from apps.schema_registry.ssd import new_id
from apps.schema_registry.ssd.naming import make_machine_key

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
FieldType = Literal["text", "integer", "decimal", "money", "boolean", "date", "enum"]

MAX_FILL = 5000
DECIMAL_SCALE = 4  # places kept by a new decimal field
MAX_SET = 1000


class ChangeError(Exception):
    """An operation that can't be applied. The message is plain words for the owner."""


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewField(_Op):
    label: Label
    type: FieldType
    description: str | None = Field(default=None, max_length=500)
    options: list[Label] | None = Field(default=None, max_length=100)
    field_id: str | None = None


class AddField(_Op):
    op: Literal["add_field"] = "add_field"
    table: str
    field: NewField
    # {record ID: value} to put into records that exist already.
    fill: dict[str, Any] = Field(default_factory=dict, max_length=MAX_FILL)


class AddChoice(_Op):
    op: Literal["add_choice"] = "add_choice"
    table: str
    field: str
    label: Label
    option_key: str | None = None


class AddTable(_Op):
    op: Literal["add_table"] = "add_table"
    label: Label
    description: str | None = Field(default=None, max_length=500)
    icon: str | None = None
    title: NewField  # the field that names each record
    fields: list[NewField] = Field(default_factory=list, max_length=50)
    table_id: str | None = None


class AddLink(_Op):
    op: Literal["add_link"] = "add_link"
    table: str
    label: Label
    to_table: str
    field_id: str | None = None
    relationship_id: str | None = None
    # {record ID: linked record ID} for records that exist already.
    fill: dict[str, str] = Field(default_factory=dict, max_length=MAX_FILL)


class ValueChange(_Op):
    record: str
    field: str
    before: Any = None
    after: Any = None


class SetValues(_Op):
    op: Literal["set_values"] = "set_values"
    table: str
    changes: list[ValueChange] = Field(min_length=1, max_length=MAX_SET)


class MergeRecords(_Op):
    """The same thing entered more than once: keep one record, move everything that links to
    the others onto it, fill its empty values from them, and delete the others."""

    op: Literal["merge_records"] = "merge_records"
    table: str
    keep: str
    merge: list[str] = Field(min_length=1, max_length=20)
    # {field ID: value} for fields the kept record has empty.
    values: dict[str, Any] = Field(default_factory=dict)


class ChoiceOption(_Op):
    key: str
    label: Label


class ConvertToChoice(_Op):
    """A text field used like a short list becomes a list of choices. Every value maps to a
    choice (``mapping``: the value as compared, without case or extra spaces -> choice key),
    so nothing is lost, and undo writes the original text back."""

    op: Literal["convert_to_choice"] = "convert_to_choice"
    table: str
    field: str
    options: list[ChoiceOption] = Field(min_length=2, max_length=100)
    mapping: dict[str, str]


class NewRecord(_Op):
    id: str
    name: Label


class ConvertToLink(_Op):
    """A text field holding the names of another table's records becomes a link to them.
    Names not in that table yet are added to it (``create``), so every value finds its
    record; undo turns the links back into the original text."""

    op: Literal["convert_to_link"] = "convert_to_link"
    table: str
    field: str
    to_table: str
    relationship_id: str | None = None
    create: list[NewRecord] = Field(default_factory=list, max_length=200)


class AddReport(_Op):
    """A saved report (a report idea). Undo removes it again."""

    op: Literal["add_report"] = "add_report"
    title: Label
    description: str = Field(default="", max_length=300)
    query: dict[str, Any]
    date_field: dict[str, Any] | None = None
    default_period: str = Field(default="all", max_length=20)
    chart: Literal["auto", "line", "bar", "number", "table", "pivot"] = "auto"
    report_id: str | None = None


# --- Restructuring (Phase 7): changes that move or remove what is there --------------------
#
# Each is proposed alone, previewed against every record, refused with the reason when the
# data doesn't allow it (two values where one must go, a value that can't become a number),
# and undone by putting the structure from before back with the values it replaced
# (``restructure.py``). Values a change takes out of the records are kept with it.

ChangeTo = Literal["text", "integer", "decimal", "money", "date", "boolean"]
FieldList = Annotated[list[str], Field(min_length=1, max_length=20)]


class Rename(_Op):
    """A new name for a table (no ``field``) or a field. IDs stay, so nothing else changes."""

    op: Literal["rename"] = "rename"
    table: str
    field: str | None = None
    label: Label


class RetireField(_Op):
    """A field nobody needs any more leaves the forms, tables and imports. Its values are
    kept with the change, so undo brings them back."""

    op: Literal["retire_field"] = "retire_field"
    table: str
    field: str


class ChangeType(_Op):
    """A field's values become another type (text to numbers, dates or yes/no, numbers to
    text, ...). Every value must convert, or the change is refused with examples."""

    op: Literal["change_type"] = "change_type"
    table: str
    field: str
    to: ChangeTo
    # How dates written like 3/12/2026 are read; settled from the values when proposed.
    date_order: Literal["day_first", "month_first"] | None = None


class MoveFields(_Op):
    """Fields typed on every record of a table (a customer's phone on each sale) move to the
    record they link to (the customer), which gets the value its records share."""

    op: Literal["move_fields"] = "move_fields"
    table: str
    fields: FieldList
    via: str  # the link field in ``table``
    new_ids: dict[str, str] = Field(default_factory=dict)  # moved field -> its ID there


class SplitTable(_Op):
    """Some fields of a table describe another thing (a supplier's name and phone on each
    purchase): they become a table of their own, one record per name, and each record of
    ``table`` links to its one."""

    op: Literal["split_table"] = "split_table"
    table: str
    fields: FieldList  # moved to the new table; ``title`` names its records
    title: str
    label: Label  # the new table
    link_label: Label | None = None  # the link field in ``table``; default: the new table's
    table_id: str | None = None
    field_id: str | None = None  # the link field
    relationship_id: str | None = None
    new_ids: dict[str, str] = Field(default_factory=dict)


Operation = Annotated[
    AddField
    | AddChoice
    | AddTable
    | AddLink
    | SetValues
    | MergeRecords
    | ConvertToChoice
    | ConvertToLink
    | AddReport
    | Rename
    | RetireField
    | ChangeType
    | MoveFields
    | SplitTable,
    Field(discriminator="op"),
]


class Operations(BaseModel):
    items: list[Operation] = Field(min_length=1, max_length=20)


RESTRUCTURE_OPS = (Rename, RetireField, ChangeType, MoveFields, SplitTable)
STRUCTURE_OPS = (
    AddField,
    AddChoice,
    AddTable,
    AddLink,
    ConvertToChoice,
    ConvertToLink,
    *RESTRUCTURE_OPS,
)
CONVERSIONS = (ConvertToChoice, ConvertToLink)


def parse(raw: list[dict[str, Any]]) -> list[Any]:
    from pydantic import ValidationError

    try:
        return Operations.model_validate({"items": raw}).items
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"][1:])
        raise ChangeError(f"This change isn't valid ({where}: {first['msg']}).") from None


def dump(ops: list[Any]) -> list[dict[str, Any]]:
    return [op.model_dump(mode="json", exclude_none=True) for op in ops]


def assign_ids(ops: list[Any]) -> list[Any]:
    """Give every new table, field, link and choice its ID (kept if already given)."""
    for op in ops:
        if isinstance(op, AddField):
            op.field.field_id = op.field.field_id or new_id("field")
        elif isinstance(op, AddTable):
            op.table_id = op.table_id or new_id("table")
            for f in [op.title, *op.fields]:
                f.field_id = f.field_id or new_id("field")
        elif isinstance(op, AddLink):
            op.field_id = op.field_id or new_id("field")
            op.relationship_id = op.relationship_id or new_id("relationship")
        elif isinstance(op, ConvertToLink):
            op.relationship_id = op.relationship_id or new_id("relationship")
        elif isinstance(op, AddReport):
            op.report_id = op.report_id or str(uuid4())
        elif isinstance(op, MoveFields):
            op.new_ids = {f: op.new_ids.get(f) or new_id("field") for f in op.fields}
        elif isinstance(op, SplitTable):
            op.table_id = op.table_id or new_id("table")
            op.field_id = op.field_id or new_id("field")
            op.relationship_id = op.relationship_id or new_id("relationship")
            op.new_ids = {f: op.new_ids.get(f) or new_id("field") for f in op.fields}
    return ops


# --- Applying to the structure document ----------------------------------------------------------


def _table(doc: dict[str, Any], table_id: str) -> dict[str, Any]:
    table = next((t for t in doc["tables"] if t["id"] == table_id), None)
    if table is None:
        raise ChangeError("A table this change needs no longer exists.")
    return table


def _field(table: dict[str, Any], field_id: str) -> dict[str, Any]:
    field = next((f for f in table["fields"] if f["id"] == field_id), None)
    if field is None:
        raise ChangeError(f"A field of {table['label']} this change needs no longer exists.")
    return field


def _free_label(items: list[dict[str, Any]], label: str, where: str) -> None:
    same = next((i for i in items if i["label"].strip().lower() == label.strip().lower()), None)
    if same is not None:
        raise ChangeError(f"{where} already has one called {same['label']}.")


def field_document(f: NewField, taken: set[str], currency: str) -> dict[str, Any]:
    key = make_machine_key(f.label, taken)
    taken.add(key)
    out: dict[str, Any] = {"id": f.field_id, "key": key, "label": f.label}
    if f.description:
        out["description"] = f.description
    if f.type == "money":
        out.update(
            type="decimal",
            precision=14,
            scale=2,
            currency=currency,
            display_role="money",
        )
    elif f.type == "enum":
        if not f.options:
            raise ChangeError(f"{f.label} needs at least one choice.")
        keys: set[str] = set()
        options = []
        for label in f.options:
            option_key = make_machine_key(label, keys)
            keys.add(option_key)
            options.append({"key": option_key, "label": label})
        out.update(type="enum", options=options)
    elif f.type == "decimal":
        out.update(type="decimal", precision=18, scale=DECIMAL_SCALE)
    else:
        out["type"] = f.type
    return out


def apply_structure(doc: dict[str, Any], ops: list[Any], *, currency: str) -> dict[str, Any]:
    """A copy of the SSD document with the structure operations added."""
    doc = copy.deepcopy(doc)
    for op in ops:
        if isinstance(op, AddField):
            table = _table(doc, op.table)
            _free_label(table["fields"], op.field.label, table["label"])
            taken = {f["key"] for f in table["fields"]}
            table["fields"].append(field_document(op.field, taken, currency))
        elif isinstance(op, AddChoice):
            table = _table(doc, op.table)
            field = _field(table, op.field)
            if field.get("type") != "enum":
                raise ChangeError(f"{field['label']} isn't a list of choices.")
            options = field.setdefault("options", [])
            _free_label(options, op.label, field["label"])
            op.option_key = op.option_key or make_machine_key(op.label, {o["key"] for o in options})
            options.append({"key": op.option_key, "label": op.label})
        elif isinstance(op, AddTable):
            _free_label(doc["tables"], op.label, "The workspace")
            keys = {t["key"] for t in doc["tables"]}
            taken: set[str] = set()
            title = field_document(op.title, taken, currency)
            if title["type"] != "text":
                raise ChangeError("A table's name field must be text.")
            title["display_role"] = "title"
            title["required"] = True
            table_doc: dict[str, Any] = {
                "id": op.table_id,
                "key": make_machine_key(op.label, keys),
                "label": op.label,
                "fields": [title, *(field_document(f, taken, currency) for f in op.fields)],
            }
            if op.description:
                table_doc["description"] = op.description
            if op.icon:
                table_doc["icon"] = op.icon
            doc["tables"].append(table_doc)
        elif isinstance(op, AddLink):
            table = _table(doc, op.table)
            target = _table(doc, op.to_table)
            _free_label(table["fields"], op.label, table["label"])
            taken = {f["key"] for f in table["fields"]}
            table["fields"].append(
                {
                    "id": op.field_id,
                    "key": make_machine_key(op.label, taken),
                    "label": op.label,
                    "type": "reference",
                }
            )
            doc["relationships"].append(
                {
                    "id": op.relationship_id,
                    "from_table": table["id"],
                    "from_field": op.field_id,
                    "to_table": target["id"],
                    "cardinality": "many_to_one",
                    "optional": True,
                    "on_delete": "set_null",
                    "description": f"Each {_one(table['label'])} may belong to one "
                    f"{_one(target['label'])}"[:120],
                }
            )
        elif isinstance(op, ConvertToChoice):
            field = _field(_table(doc, op.table), op.field)
            if field.get("type") != "text":
                raise ChangeError(f"{field['label']} isn't text any more.")
            for extra in ("max_length", "unique", "default"):
                field.pop(extra, None)
            field["type"] = "enum"
            field["options"] = [o.model_dump() for o in op.options]
        elif isinstance(op, ConvertToLink):
            table = _table(doc, op.table)
            target = _table(doc, op.to_table)
            field = _field(table, op.field)
            if field.get("type") != "text":
                raise ChangeError(f"{field['label']} isn't text any more.")
            for extra in ("max_length", "unique", "default", "display_role"):
                field.pop(extra, None)
            field["type"] = "reference"
            doc["relationships"].append(
                {
                    "id": op.relationship_id,
                    "from_table": table["id"],
                    "from_field": op.field,
                    "to_table": target["id"],
                    "cardinality": "many_to_one",
                    "optional": not field.get("required", False),
                    "on_delete": "restrict" if field.get("required") else "set_null",
                    "description": f"Each {_one(table['label'])} may belong to one "
                    f"{_one(target['label'])}"[:120],
                }
            )
        elif isinstance(op, RESTRUCTURE_OPS):
            from .restructure import structure

            doc = structure(doc, op, currency=currency)
    return doc


def _one(label: str) -> str:
    """'Sales' -> 'sale', for the link's plain sentence. Good enough for a description."""
    word = label.strip().lower()
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def remove_structure(doc: dict[str, Any], ops: list[Any]) -> dict[str, Any]:
    """A copy of the document without what ``ops`` added (undo), newest first."""
    doc = copy.deepcopy(doc)
    for op in reversed(ops):
        if isinstance(op, AddField):
            table = _table(doc, op.table)
            table["fields"] = [f for f in table["fields"] if f["id"] != op.field.field_id]
        elif isinstance(op, AddChoice):
            field = _field(_table(doc, op.table), op.field)
            field["options"] = [o for o in field.get("options", []) if o["key"] != op.option_key]
        elif isinstance(op, AddTable):
            doc["tables"] = [t for t in doc["tables"] if t["id"] != op.table_id]
        elif isinstance(op, AddLink):
            table = _table(doc, op.table)
            table["fields"] = [f for f in table["fields"] if f["id"] != op.field_id]
            doc["relationships"] = [
                r for r in doc["relationships"] if r["id"] != op.relationship_id
            ]
        elif isinstance(op, ConvertToLink):
            # The field itself is put back by the engine, from the copy kept when applied.
            doc["relationships"] = [
                r for r in doc["relationships"] if r["id"] != op.relationship_id
            ]
    return doc


def added_ids(ops: list[Any]) -> dict[str, set[str]]:
    """The tables, fields and links the operations add."""
    out: dict[str, set[str]] = {"tables": set(), "fields": set(), "relationships": set()}
    for op in ops:
        if isinstance(op, AddField):
            out["fields"].add(op.field.field_id)
        elif isinstance(op, AddTable):
            out["tables"].add(op.table_id)
            out["fields"].update(f.field_id for f in [op.title, *op.fields])
        elif isinstance(op, AddLink):
            out["fields"].add(op.field_id)
            out["relationships"].add(op.relationship_id)
        elif isinstance(op, ConvertToLink):
            out["relationships"].add(op.relationship_id)
    return out
