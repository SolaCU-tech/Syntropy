"""Change how a value is worked out after the workspace is live (ADR-32).

Owners and admins write a rule the way they write a spreadsheet formula, with field names in
square brackets: ``=[Quantity]*[Unit price]``. A field of a linked record is
``[Product].[Unit price]``; another table is named before ``!``: ``=SUMIFS(Sales![Amount],
Sales![Customer],[Name])``. The same translator that reads the owner's files reads it, and the
rule is shown back in plain words before it is saved. Saving publishes a new structure version.

* A new filled-in rule (a value copied or chosen when a record is saved) fills in the records
  that have no value yet; values already there are kept, as they were on the day.
* Removing a live rule keeps the values it worked out, now as typed values.
* Confirming a rule the AI reasoned out (nothing to check it against) marks it as the owner's.
"""

import copy
import re
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.audit.log import record
from apps.ingestion.formulas import Untranslatable, translate_named

from . import registry
from .ssd import SSDValidationError


class RuleEditError(Exception):
    """A rule we can't use. The message is plain words for the owner."""


def _document(workspace) -> tuple[Any, dict[str, Any]]:
    version = registry.get_active_version(workspace)
    if version is None:
        raise RuleEditError("This workspace doesn't have a published structure yet.")
    document = registry.to_document(version)
    for key in registry.ENVELOPE_KEYS:
        if key != "spec_version":
            document.pop(key, None)
    return version, document


def _find(document: dict[str, Any], table_id: str, field_id: str | None = None):
    table = next((t for t in document["tables"] if t["id"] == table_id), None)
    if table is None:
        raise RuleEditError("That table doesn't exist.")
    if field_id is None:
        return table, None
    field = next((f for f in table["fields"] if f["id"] == field_id), None)
    if field is None:
        raise RuleEditError("That field doesn't exist.")
    return table, field


# --- Reading the rules of a table ---------------------------------------------------------------


def table_rules(workspace, table_id: str) -> dict[str, Any]:
    """Every field of the table, with its rule in plain words, and the names a rule can use."""
    from apps.ai.formula_rules import describe

    _version, document = _document(workspace)
    table, _ = _find(document, table_id)
    rels = {r["from_field"]: r for r in document["relationships"]}
    tables = {t["id"]: t for t in document["tables"]}
    fields = []
    for f in table["fields"]:
        rule = f.get("rule")
        fields.append(
            {
                "id": f["id"],
                "label": f["label"],
                "type": f["type"],
                "rule": rule,
                "words": describe(document, table["id"], f) if rule else None,
                "origin": (rule or {}).get("origin"),
                "live": bool(rule) and rule["kind"] != "fill",
                "can_have_rule": not f.get("balance")
                and not f.get("generated")
                and f["type"] in ("integer", "decimal", "text", "enum", "reference"),
            }
        )
    links = []
    for f in table["fields"]:
        rel = rels.get(f["id"])
        if f["type"] == "reference" and rel is not None and not rel.get("to_field"):
            target = tables[rel["to_table"]]
            links.append(
                {
                    "field": f["label"],
                    "table": target["label"],
                    "fields": [x["label"] for x in target["fields"]],
                }
            )
    linked_here = []
    for rel in document["relationships"]:
        if rel["to_table"] == table["id"] and not rel.get("to_field"):
            source = tables[rel["from_table"]]
            via = next(x for x in source["fields"] if x["id"] == rel["from_field"])
            linked_here.append(
                {
                    "table": source["label"],
                    "by": via["label"],
                    "fields": [
                        x["label"] for x in source["fields"] if x["type"] in ("integer", "decimal")
                    ],
                }
            )
    from apps.storage.rule_checks import status_for

    checks = status_for(workspace, [f["id"] for f in fields])
    for f in fields:
        f["check"] = checks.get(f["id"]) if f["origin"] == "ai" else None
    return {
        "table": {"id": table["id"], "label": table["label"]},
        "fields": fields,
        "links": links,
        "linked_here": linked_here,
    }


# --- Writing a rule ---------------------------------------------------------------------------

_LINKED = re.compile(r"\[(?P<link>(?:[^\]]|\]\])+)\]\.\[(?P<field>(?:[^\]]|\]\])+)\]")


def _sheet_name(label: str) -> str:
    if re.fullmatch(r"[A-Za-z_][\w.]*", label):
        return label
    return "'" + label.replace("'", "''") + "'"


def _expand_links(text: str, document: dict[str, Any], table: dict[str, Any]) -> str:
    """``[Product].[Unit price]`` -> the INDEX/MATCH lookup the translator reads."""
    rels = {r["from_field"]: r for r in document["relationships"]}
    tables = {t["id"]: t for t in document["tables"]}

    def lookup(m: re.Match) -> str:
        link_label = m.group("link").replace("]]", "]")
        link = next(
            (
                f
                for f in table["fields"]
                if f["label"].casefold() == link_label.casefold() and f["type"] == "reference"
            ),
            None,
        )
        if link is None or link["id"] not in rels:
            raise RuleEditError(f"'{link_label}' isn't a link in {table['label']}.")
        target = tables[rels[link["id"]]["to_table"]]
        title = next((f for f in target["fields"] if f.get("display_role") == "title"), None)
        key = (title or target["fields"][0])["label"]
        sheet = _sheet_name(target["label"])
        return f"INDEX({sheet}![{m.group('field')}],MATCH([{m.group('link')}],{sheet}![{key}],0))"

    parts = re.split(r'("(?:[^"]|"")*")', text)
    return "".join(p if p.startswith('"') else _LINKED.sub(lookup, p) for p in parts)


def build_rule(
    workspace, table_id: str, field_id: str, formula: str
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """The document with the rule on the field, the rule, and the rule in plain words."""
    from apps.ai.formula_rules import Unresolved, _install, _resolve, _Resolver

    _version, document = _document(workspace)
    table, field = _find(document, table_id, field_id)
    if field.get("balance") or field.get("generated"):
        raise RuleEditError(f"{field['label']} is already worked out another way.")
    text = (formula or "").strip()
    if not text:
        raise RuleEditError("Write how the value is worked out.")
    if len(text) > 1000:
        raise RuleEditError("That rule is too long.")
    # Each table reads as a sheet named after it, each field as a column named after it.
    plain = copy.deepcopy(document)
    plain["source_mappings"] = []
    plan = {t["id"]: {"source_sheet": t["label"], "one_record_per": "row"} for t in plain["tables"]}
    resolver = _Resolver(plain, plan)
    letters = {}
    for t in plain["tables"]:
        letters[t["label"]] = {_letter(i): f["label"] for i, f in enumerate(t["fields"])}
    try:
        expanded = _expand_links(text, plain, table)
        rule = translate_named(expanded, table["label"], letters)
        ssd_rule = _resolve(resolver, table, table["label"], rule)
    except Untranslatable as exc:
        raise RuleEditError(f"We couldn't read that rule: {exc}.") from None
    except Unresolved as exc:
        raise RuleEditError(f"We couldn't use that rule: {exc}.") from None
    if any(r == field["id"] for r in _reads(ssd_rule)):
        raise RuleEditError(f"{field['label']} can't be worked out from itself.")
    ssd_rule["origin"] = "manual"
    installed = _install(document, table, field, ssd_rule, workspace.currency)
    if installed is None:
        raise RuleEditError(
            f"That rule doesn't fit {field['label']}: check the kinds of value it reads."
        )
    target, words = installed
    return document, target["rule"], words


def _letter(i: int) -> str:
    from apps.ingestion.profiling import column_letter

    return column_letter(i)


def _reads(rule: dict[str, Any]) -> list[str]:
    from apps.schema_registry.ssd import rules as rule_lang

    out = []
    for key in ("expr", "of"):
        if rule.get(key):
            out += [r.field for r in rule_lang.refs(rule[key])]
    return out


def save_rule(workspace, user, table_id: str, field_id: str, formula: str) -> str:
    """Put the rule on the field as a new published version. Returns the plain words."""
    from apps.storage.store import get_record_store

    document, rule, words = build_rule(workspace, table_id, field_id, formula)
    with transaction.atomic():
        _publish(workspace, user, document)
        if rule["kind"] == "fill":
            _fill_blanks(get_record_store(workspace), table_id, field_id)
        label = _find(document, table_id, field_id)[1]["label"]
        record(
            workspace,
            "rule_changed",
            f"Changed how {label} is worked out: {words}",
            actor=user,
            table_id=table_id,
            data={"field": field_id, "rule": rule},
        )
    return words


def remove_rule(workspace, user, table_id: str, field_id: str) -> None:
    """Make the field typed in again. Live values become typed values, so nothing is lost."""
    from apps.storage.store import get_record_store

    _version, document = _document(workspace)
    _table, field = _find(document, table_id, field_id)
    rule = field.get("rule")
    if not rule:
        raise RuleEditError(f"{field['label']} isn't worked out.")
    with transaction.atomic():
        frozen = {}
        if rule["kind"] != "fill":
            store = get_record_store(workspace)
            rows = list(store.queryset(table_id))
            frozen = {r.id: r.values.get(field_id) for r in store.hydrate(table_id, rows)}
        field.pop("rule", None)
        if str(field.get("description", "")).startswith("Worked out:"):
            field.pop("description", None)
        _publish(workspace, user, document)
        if frozen:
            _write(get_record_store(workspace), table_id, field_id, frozen)
        record(
            workspace,
            "rule_removed",
            f"{field['label']} is typed in now, not worked out",
            actor=user,
            table_id=table_id,
            data={"field": field_id, "rule": rule},
        )


def confirm_rule(workspace, user, table_id: str, field_id: str) -> None:
    """The owner says a rule the AI reasoned out is right."""
    _version, document = _document(workspace)
    _table, field = _find(document, table_id, field_id)
    rule = field.get("rule")
    if not rule:
        raise RuleEditError(f"{field['label']} isn't worked out.")
    if rule.get("origin") == "manual":
        return
    rule["origin"] = "manual"
    with transaction.atomic():
        _publish(workspace, user, document)
        from apps.storage.models import RuleCheck

        RuleCheck.objects.filter(workspace=workspace, field_id=field_id).update(
            status=RuleCheck.Status.CHECKED
        )
        record(
            workspace,
            "rule_confirmed",
            f"Confirmed how {field['label']} is worked out",
            actor=user,
            table_id=table_id,
            data={"field": field_id},
        )


def _publish(workspace, user, document: dict[str, Any]) -> None:
    try:
        draft = registry.create_draft(workspace, document, created_by=user)
        registry.publish(draft, published_by=user)
    except SSDValidationError as exc:
        raise RuleEditError(exc.errors[0]["message"] if exc.errors else str(exc)) from None


def _fill_blanks(store, table_id: str, field_id: str) -> None:
    from apps.storage import fills

    table = store.schema.table(table_id)
    rows = list(store.queryset(table_id))
    field = table.field_by_id(field_id)
    if field is not None and field in fills.link_fill_fields(table):
        # A link: copied from the linked record's link, onto records with none yet.
        for stored in store.hydrate(table_id, rows):
            if stored.values.get(field_id):
                continue
            found = fills.linked_links(store.workspace, store.schema.ssd, table, stored.values)
            if found.get(field_id):
                store._write_links(table, stored.id, {field_id: found[field_id]})
        return
    values = {}
    for stored in store.hydrate(table_id, rows):
        if stored.values.get(field_id) is not None:
            continue
        worked = fills.work_out(store.workspace, table, stored.values, ssd=store.schema.ssd)
        if worked.get(field_id) is not None:
            values[stored.id] = worked[field_id]
    _write(store, table_id, field_id, values)


def _write(store, table_id: str, field_id: str, values: dict[Any, Any]) -> None:
    from apps.storage.models import BusinessRecord

    if not values:
        return
    now = timezone.now()
    changed = []
    for row in store.queryset(table_id).filter(id__in=list(values)):
        value = values[row.id]
        data = dict(row.data)
        if value is None:
            data.pop(field_id, None)
        else:
            data[field_id] = value
        if data != row.data:
            row.data, row.version, row.updated_at = data, row.version + 1, now
            row.schema_version = store.schema.version
            changed.append(row)
    BusinessRecord.objects.bulk_update(
        changed, ["data", "version", "updated_at", "schema_version"], batch_size=500
    )
