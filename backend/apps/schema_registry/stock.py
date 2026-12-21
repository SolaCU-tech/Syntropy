"""Stock tracking: add a worked-out "In stock" field where a structure supports it (ADR-29).

Stock on hand is never typed in. It is the last stock count plus stock received minus quantity
sold, counting only records added after that count. This module finds the pieces in a raw SSD
document (a products-like table with a stock number, and tables that link to it with a
quantity) and adds the worked-out field. New builds get it at review time; existing
workspaces get it from ``manage.py add_stock_tracking``.

It works on raw documents (dicts), so the AI builder and the registry can both use it, and
it never removes or retypes anything: it only adds one field and may relabel the count.
"""

import re
from typing import Any

from .ssd import make_machine_key, new_id

IN_STOCK_LABEL = "In stock"
COUNT_LABEL = "Stock count"
DESCRIPTION = (
    "Worked out by Syntropy: the last stock count, plus stock received, minus quantity sold "
    "since that count. Change the stock count after counting your shelves."
)

_NUMERIC = ("integer", "decimal")
_PRODUCT = re.compile(
    r"product|item|stock|menu|good|drug|medicine|inventory|material|ingredient|part|sku|article"
)
_STOCK = re.compile(r"stock|on_hand|inventory|qty|quantity|units|available")
# Totals of movements are not a count of what is there now.
_NOT_STOCK = re.compile(
    r"reorder|minimum|min_|low|price|cost|value|amount|level|alert|threshold|target|plan"
    r"|restock|sold|sale|receiv|order|accept|deliver|purchas|damag|expir|return|handled"
)
# Words that say "what is there now"; preferred among the candidates.
_NOW = re.compile(r"current|on_hand|in_stock|available|shelf|balance|remaining|left")
_AMOUNT = re.compile(r"quantity|qty|units|count|pieces|pcs|number|amount_sold|bags|cartons")
_NOT_AMOUNT = re.compile(
    r"price|cost|total|paid|amount_paid|value|discount|tax|ordered|requested|damag|expir"
    r"|reject|return|short|target|plan"
)
# Among amounts, what actually arrived beats what was asked for.
_ARRIVED = re.compile(r"accept|receiv|deliver|good|net")
# Status options that mean a record didn't happen: those records don't move stock.
_UNDONE = re.compile(r"cancel|return|void|refund|reject|fail|declin|revers")
_ADD = re.compile(r"purchase|restock|receiv|deliver|stock_in|supply|supplie|goods_in|intake|bought")
_SUBTRACT = re.compile(r"sale|sold|order|invoice|transaction|receipt|issue|usage|used|dispatch")
_CUSTOMER = re.compile(r"customer|client|buyer|debtor|patient|guest|member")
_SUPPLIER = re.compile(r"supplier|vendor|wholesaler|distributor|manufacturer")


def _words(item: dict[str, Any]) -> str:
    return f"{item.get('key', '')} {re.sub(r'[^a-z0-9]+', '_', item.get('label', '').lower())}"


def _stock_field(table: dict[str, Any]) -> dict[str, Any] | None:
    candidates = [
        f
        for f in table["fields"]
        if f.get("type") in _NUMERIC
        and not f.get("balance")
        and not f.get("rule")
        and f.get("display_role") != "money"
        and _STOCK.search(_words(f))
        and not _NOT_STOCK.search(_words(f))
    ]
    candidates.sort(key=lambda f: (not _NOW.search(_words(f)), f.get("display_role") != "quantity"))
    return candidates[0] if candidates else None


def _amount_field(table: dict[str, Any]) -> dict[str, Any] | None:
    candidates = [
        f
        for f in table["fields"]
        if f.get("type") in _NUMERIC
        and not f.get("balance")
        and (f.get("rule") or {}).get("kind") not in ("formula", "total")
        and f.get("display_role") != "money"
        and (f.get("display_role") == "quantity" or _AMOUNT.search(_words(f)))
        and not _NOT_AMOUNT.search(_words(f))
    ]
    candidates.sort(
        key=lambda f: (not _ARRIVED.search(_words(f)), f.get("display_role") != "quantity")
    )
    return candidates[0] if candidates else None


def _done_only(source: dict[str, Any]) -> dict[str, Any] | None:
    """A condition leaving out records whose status says they didn't happen (cancelled,
    returned), or None when the table has no such status."""
    for f in source["fields"]:
        if f.get("type") != "enum":
            continue
        undone = [o["key"] for o in f.get("options") or [] if _UNDONE.search(_words(o))]
        if undone and len(undone) < len(f.get("options") or []):
            return {"left": {"field": f["id"]}, "is": "not_in", "values": undone}
    return None


def _direction(doc: dict[str, Any], source: dict[str, Any]) -> str | None:
    """Whether records of ``source`` add stock (deliveries) or take it away (sales)."""
    tables = {t["id"]: t for t in doc["tables"]}
    linked = [
        _words(tables[r["to_table"]])
        for r in doc.get("relationships", [])
        if r["from_table"] == source["id"] and r["to_table"] in tables
    ]
    if any(_SUPPLIER.search(w) for w in linked):
        return "add"
    if any(_CUSTOMER.search(w) for w in linked):
        return "subtract"
    words = _words(source)
    if _ADD.search(words):
        return "add"
    if _SUBTRACT.search(words):
        return "subtract"
    return None


def add_stock_tracking(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Add an "In stock" field to each table that supports one. Changes ``doc`` in place.

    Returns one assumption per field added (table label, field label, message), so the
    review screen can list what was done.
    """
    tables = {t["id"]: t for t in doc.get("tables", [])}
    added: list[dict[str, Any]] = []
    for table in doc.get("tables", []):
        if any(f.get("balance") for f in table["fields"]):
            continue
        if table.get("starters") is not None and "stock_levels" not in table["starters"]:
            continue  # the design said this table doesn't hold stock
        words = _words(table)
        if not _PRODUCT.search(words) or _SUBTRACT.search(words) or _ADD.search(words):
            continue
        start = _stock_field(table)
        if start is None:
            continue
        moves: dict[str, list[dict[str, str]]] = {"add": [], "subtract": []}
        names: dict[str, list[str]] = {"add": [], "subtract": []}
        rels = doc.get("relationships", [])
        # Movements link here directly, or through a record in between (a delivery links to
        # a product, and the product to this inventory record).
        routes = [(rel, None) for rel in rels if rel["to_table"] == table["id"]]
        for hop in [r for r in rels if r["to_table"] == table["id"] and not r.get("to_field")]:
            middle = tables.get(hop["from_table"])
            if middle is None or _amount_field(middle) is not None and _direction(doc, middle):
                continue
            routes += [(rel, hop) for rel in rels if rel["to_table"] == hop["from_table"]]
        for rel, hop in routes:
            source = tables.get(rel["from_table"])
            if rel.get("to_field") or source is None or source["id"] == table["id"]:
                continue
            amount = _amount_field(source)
            direction = _direction(doc, source)
            if amount is None or direction is None:
                continue
            move: dict[str, Any] = {"via": rel["from_field"], "amount": amount["id"]}
            if hop is not None:
                move["then"] = hop["from_field"]
            done = _done_only(source)
            if done is not None:
                move["where"] = done
            moves[direction].append(move)
            note = " (leaving out cancelled and returned ones)" if done else ""
            names[direction].append(f"{amount['label'].lower()} in {source['label']}{note}")
        if not moves["subtract"]:
            continue

        keys = {f["key"] for f in table["fields"]}
        field: dict[str, Any] = {
            "id": new_id("field"),
            "key": make_machine_key(IN_STOCK_LABEL, keys),
            "label": IN_STOCK_LABEL,
            "description": DESCRIPTION,
            "type": start["type"],
            "display_role": "quantity",
            "balance": {"start": start["id"], **moves},
        }
        if start["type"] == "decimal":
            field["scale"] = start.get("scale", 0)
            if start.get("precision"):
                field["precision"] = start["precision"]
        old_label = start["label"]
        if "count" not in old_label.lower():
            start["label"] = COUNT_LABEL
        index = table["fields"].index(start)
        table["fields"].insert(index + 1, field)

        parts = (
            [f"the stock count (was '{old_label}')"]
            if start["label"] != old_label
            else [f"'{old_label}'"]
        )
        if names["add"]:
            parts.append("plus " + " and ".join(names["add"]))
        parts.append("minus " + " and ".join(names["subtract"]))
        added.append(
            {
                "kind": "stock_tracking",
                "table": table["label"],
                "field": IN_STOCK_LABEL,
                "field_id": field["id"],
                "message": f"Added '{IN_STOCK_LABEL}' to {table['label']}, worked out from "
                + ", ".join(parts)
                + ". It updates by itself as records are added.",
            }
        )
    return added


def track_stock(workspace: Any, *, user: Any = None) -> list[dict[str, Any]]:
    """Give an existing workspace worked-out stock, as a new structure version.

    Each stock count already typed in is taken as the count today, so sales recorded before
    this change don't come off it again. The Stock levels starter report moves to the new
    field. Returns what was added (empty when nothing applies or it's already there).
    """
    from django.db import transaction

    from apps.reports.models import Report
    from apps.reports.starters import stock_levels
    from apps.storage.balances import set_anchors
    from apps.storage.models import BusinessRecord

    from . import registry

    with transaction.atomic():
        version = registry.get_active_version(workspace)
        if version is None:
            return []
        document = registry.to_document(version)
        added = add_stock_tracking(document)
        if not added:
            return []
        draft = registry.create_draft(workspace, document, created_by=user)
        published = registry.publish(draft, published_by=user)
        ssd = registry.to_ssd(published)
        for table, field in ssd.balance_fields():
            ids = BusinessRecord.objects.filter(workspace=workspace, table_id=table.id).values_list(
                "id", flat=True
            )
            set_anchors(workspace, [field.balance.start], list(ids))  # type: ignore[union-attr]
        plan = stock_levels(ssd)
        if plan is not None:
            Report.objects.filter(workspace=workspace, starter_key="stock_levels").update(
                query=plan["query"], schema_version=published.number
            )
    return added
