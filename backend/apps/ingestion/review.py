"""The review screen's data: "Here's your workspace" (spec section 17)."""

from collections import defaultdict
from typing import Any

from apps.ai.proposal import singular
from apps.schema_registry import registry
from apps.tenancy.models import Workspace

from .mapping import MUST
from .models import GenerationJob, ReviewItem

GROUP_TITLES = {
    "ambiguous_date": "Dates that could be read two ways",
    "possible_duplicate": "Possible duplicates",
    "unreadable_value": "Values we couldn't read",
    "missing_required": "Missing values",
    "unknown_option": "Values outside the choices",
    "orphan_link": "Names that don't match",
    "reconciliation_mismatch": "Numbers that don't add up",
    "design": "Things to check in the design",
    "rule_mismatch": "Worked-out values your file disagrees with",
    "worked_out_mismatch": "Worked-out values your file disagrees with",
    "qa_flag": "Our independent check found",
    "low_confidence": "How sure we are",
}
GROUP_ORDER = list(GROUP_TITLES)
ITEMS_PER_GROUP = 200


def build_review(job: GenerationJob) -> dict[str, Any]:
    document = registry.to_document(job.draft) if job.draft_id else {"tables": []}
    tables = document.get("tables", [])
    relationships = document.get("relationships", [])
    labels = {t["id"]: t["label"] for t in tables}
    field_labels = {f["id"]: f["label"] for t in tables for f in t["fields"]}
    columns = {m["field"]: m["column"] for m in document.get("source_mappings", [])}

    items = list(job.review_items.filter(current=True))
    must = [i for i in items if i.severity == MUST]
    assumed = [i for i in items if i.severity != MUST]
    open_must = sum(1 for i in must if i.status == ReviewItem.Status.OPEN)

    grouped: dict[tuple[str, str], list[ReviewItem]] = defaultdict(list)
    for item in must:
        grouped[(item.kind, item.group_key)].append(item)
    groups = []
    for (kind, group_key), members in sorted(
        grouped.items(),
        key=lambda kv: (GROUP_ORDER.index(kv[0][0]) if kv[0][0] in GROUP_ORDER else 99, kv[0][1]),
    ):
        title = GROUP_TITLES.get(kind, kind.replace("_", " ").capitalize())
        if group_key in field_labels:
            title = f"{title}: {field_labels[group_key]}"
        elif group_key in labels:
            title = f"{title}: {labels[group_key]}"
        shared = set(members[0].choices)
        for m in members[1:]:
            shared &= set(m.choices)
        groups.append(
            {
                "kind": kind,
                "group_key": group_key,
                "title": title,
                "severity": MUST,
                "open": sum(1 for m in members if m.status == ReviewItem.Status.OPEN),
                "total": len(members),
                # Batch choices: those every item in the group offers, minus ones that need
                # a typed value or a chosen option per item.
                "choices": [
                    c
                    for c in members[0].choices
                    if c in shared and c not in ("value", "use_option")
                ],
                "items": members[:ITEMS_PER_GROUP],
            }
        )

    incoming: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rel in relationships:
        incoming[rel["to_table"]].append(rel)
    table_rows = []
    for t in tables:
        count = int(job.table_counts.get(t["id"], 0))
        noun = t["label"].lower() if count != 1 else singular(t["label"]).lower()
        parts = [f"{count:,} {noun}."]
        for rel in incoming[t["id"]]:
            parts.append(
                f"A {singular(t['label']).lower()} can have many "
                f"{labels[rel['from_table']].lower()}."
            )
        table_rows.append(
            {
                "id": t["id"],
                "key": t["key"],
                "label": t["label"],
                "description": t.get("description"),
                "icon": t.get("icon"),
                "records": count,
                "sentence": " ".join(parts),
                "fields": [
                    {
                        "id": f["id"],
                        "key": f["key"],
                        "label": f["label"],
                        "type": "money" if f.get("currency") else f["type"],
                        "logical_type": f["type"],
                        "required": f.get("required", False),
                        "unique": f.get("unique", False),
                        "display_role": f.get("display_role"),
                        "options": [o["label"] for o in f.get("options") or []],
                        "source_column": columns.get(f["id"]),
                    }
                    for f in t["fields"]
                ],
            }
        )
    rels = [
        {
            "id": r["id"],
            "from_table": r["from_table"],
            "from_field": r["from_field"],
            "to_table": r["to_table"],
            "from_label": labels.get(r["from_table"], ""),
            "to_label": labels.get(r["to_table"], ""),
            "field_label": field_labels.get(r["from_field"], ""),
            "sentence": r["description"],
            "cardinality": r.get("cardinality", "many_to_one"),
            "optional": r.get("optional", True),
            "on_delete": r.get("on_delete", "restrict"),
        }
        for r in relationships
    ]
    return {
        "job": job,
        "summary": job.summary,
        "tables": table_rows,
        "relationships": rels,
        "reconciliation": job.reconciliation,
        "groups": groups,
        "assumptions": assumed,
        "must_decide": open_must,
        "can_activate": open_must == 0
        and job.status == GenerationJob.Status.READY
        and job.workspace.status == Workspace.Status.SETUP
        and job.activation_status not in ("queued", "running", "done"),
        "cost_usd": job.cost_usd,
    }
