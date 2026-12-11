"""The generation pipeline as plain functions (spec section 7, steps 2 to 7).

``propose_and_check`` and ``map_and_collect`` know nothing about Celery, HTTP or the
database, so the background job and the evaluation set run exactly the same code. The job
(``tasks.py``) adds persistence, stages and notifications around them.
"""

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.conf import settings

from apps.ai.client import UsageSink, ask_json
from apps.ai.prompts import (
    PROPOSAL_SYSTEM,
    QA_SYSTEM,
    business_payload,
    design_summary,
    proposal_prompt,
    qa_prompt,
    sheet_summary,
)
from apps.ai.proposal import PROPOSAL_JSON_SCHEMA, Proposal, SourceSheet, build_ssd
from apps.ai.providers import JsonRequest
from apps.ai.qa import QA_JSON_SCHEMA, QAReport
from apps.schema_registry.ssd import SSD, SSDValidationError, parse_ssd

from . import cells
from .facts import fact_sheet
from .formulas import readable
from .mapping import ASSUMED, MUST, Item, MappingResult, SheetKey, run_mapping
from .profiling import SheetData, profile_sheet


@dataclass
class SourceInput:
    file: str
    sheets: list[SheetData]


@dataclass
class BusinessInput:
    name: str
    business_type: str
    description: str
    quick_facts: list[str]
    currency: str


@dataclass
class Design:
    status: str  # "ready" or "needs_info"
    reason: str = ""
    summary: str = ""
    proposal: dict[str, Any] = field(default_factory=dict)
    qa: dict[str, Any] = field(default_factory=dict)
    document: dict[str, Any] = field(default_factory=dict)
    plan: dict[str, dict[str, Any]] = field(default_factory=dict)
    base_items: list[Item] = field(default_factory=list)


def _fp(*parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]
    return f"{parts[0]}|{digest}"


def sheets_by_key(sources: list[SourceInput]) -> dict[SheetKey, SheetData]:
    return {(s.file, sheet.name): sheet for s in sources for sheet in s.sheets}


def column_repeats(sheet: SheetData) -> tuple[frozenset[str], frozenset[str]]:
    """(headers whose filled values repeat, headers filled on every row with no repeats).

    The builder uses these to check the AI's unique marks against the owner's file."""
    repeating, distinct = set(), set()
    for i, header in enumerate(sheet.headers):
        seen: set[str] = set()
        blanks = 0
        for value in sheet.column(i):
            if cells.is_blank(value):
                blanks += 1
                continue
            k = cells.normalize_key(value)
            if k in seen:
                repeating.add(header)
                break
            seen.add(k)
        else:
            if not blanks and len(seen) >= 2:
                distinct.add(header)
    return frozenset(repeating), frozenset(distinct)


def fraction_columns(sheet: SheetData) -> frozenset[str]:
    """Headers whose filled values are all numbers from -1 to 1, some of them in between
    (0.0133, 0.69): a percent kept as a fraction, as spreadsheets store 1.33%."""
    out = set()
    for i, header in enumerate(sheet.headers):
        values = [v for v in sheet.column(i) if not cells.is_blank(v)]
        numbers = []
        for v in values:
            parsed = cells.parse_number(v)
            if parsed.certainty != cells.Certainty.CERTAIN:
                break
            numbers.append(abs(Decimal(parsed.value)))
        else:
            if numbers and max(numbers) <= 1 and any(0 < n < 1 for n in numbers):
                out.add(header)
    return frozenset(out)


def _source_sheet(file: str, sheet: SheetData) -> SourceSheet:
    repeating, distinct = column_repeats(sheet)
    return SourceSheet(
        file=file,
        sheet=sheet.name,
        headers=sheet.headers,
        repeating=repeating,
        distinct=distinct,
        fractions=fraction_columns(sheet),
        formulas={h: (f.text, f.row) for h, f in sheet.formulas.items()},
        varying=frozenset(h for h, f in sheet.formulas.items() if f.varies),
        letters=dict(sheet.letters),
        rows=[r.cells for r in sheet.rows],
        row_numbers=[r.number for r in sheet.rows],
    )


def build_payload(business: BusinessInput, sources: list[SourceInput]) -> dict[str, Any]:
    letters = {sheet.name: sheet.letters for s in sources for sheet in s.sheets}

    def formulas(sheet: SheetData) -> dict[str, str]:
        return {h: readable(f.text, sheet.name, letters)[:300] for h, f in sheet.formulas.items()}

    return business_payload(
        business_name=business.name,
        business_type=business.business_type,
        description=business.description,
        quick_facts=business.quick_facts,
        currency=business.currency,
        sheets=[
            sheet_summary(s.file, profile_sheet(sheet), formulas(sheet))
            for s in sources
            for sheet in s.sheets
            if sheet.headers and sheet.rows
        ],
        facts=fact_sheet([(s.file, sheet) for s in sources for sheet in s.sheets])
        if settings.AI_FACT_SHEET
        else None,
    )


def propose_and_check(
    business: BusinessInput, sources: list[SourceInput], sink: UsageSink
) -> Design:
    """Steps 3 to 5: proposal, SSD build and validation, independent QA."""
    threshold = float(settings.AI_REVIEW_CONFIDENCE_THRESHOLD)
    payload = build_payload(business, sources)
    proposal = ask_json(
        JsonRequest(
            purpose="proposal",
            system=PROPOSAL_SYSTEM,
            prompt=proposal_prompt(payload),
            schema=PROPOSAL_JSON_SCHEMA,
            max_output_tokens=settings.AI_MAX_OUTPUT_TOKENS,
        ),
        Proposal,
        sink,
    )
    design = Design(
        status="ready",
        summary=proposal.business_summary,
        proposal=proposal.model_dump(mode="json"),
    )
    if proposal.abstain or not proposal.tables:
        design.status = "needs_info"
        design.reason = proposal.abstain_reason or "The description and files weren't enough."
        return design

    built = build_ssd(
        proposal,
        [_source_sheet(s.file, sheet) for s in sources for sheet in s.sheets if sheet.headers],
        currency=business.currency,
    )
    try:
        parse_ssd(built.document)
    except SSDValidationError as exc:
        design.status = "needs_info"
        design.reason = f"The proposed design didn't pass our checks: {exc.errors[0]['message']}"
        return design
    design.document = built.document
    design.plan = built.plan

    qa = ask_json(
        JsonRequest(
            purpose="qa",
            system=QA_SYSTEM,
            prompt=qa_prompt(payload, design_summary(built.document, built.plan)),
            schema=QA_JSON_SCHEMA,
            max_output_tokens=8192,  # room for reasoning models
        ),
        QAReport,
        sink,
    )
    design.qa = qa.model_dump(mode="json")
    if qa.verdict == "reject":
        design.status = "needs_info"
        design.reason = qa.summary or "Our check found the design wouldn't work."
        return design

    items: list[Item] = []
    for flag in built.flags:
        if flag.get("kind") == "rule_mismatch":
            items.append(
                Item(
                    fingerprint=_fp("rule_mismatch", flag["field_id"], flag["message"]),
                    kind="rule_mismatch",
                    severity=MUST,
                    message=flag["message"],
                    group_key="design",
                    field_id=flag["field_id"],
                    choices=["apply_rule", "keep_typed"],
                    payload={"table": flag["table"], "field": flag["field"], "rule": flag["rule"]},
                )
            )
            continue
        items.append(
            Item(
                fingerprint=_fp("design", flag.get("table", ""), flag["message"]),
                kind="design",
                severity=MUST,
                message=flag["message"],
                group_key="design",
                choices=["accept"],
                payload={"table": flag.get("table"), "field": flag.get("field")},
            )
        )
    for issue in qa.issues:
        severity = MUST if issue.severity in ("error", "warning") else ASSUMED
        items.append(
            Item(
                fingerprint=_fp("qa_flag", issue.message),
                kind="qa_flag",
                severity=severity,
                message=issue.message,
                group_key="design",
                choices=["accept"] if severity == MUST else [],
                payload={
                    "table": issue.table,
                    "field": issue.field,
                    "severity": issue.severity,
                    "confidence": issue.confidence,
                },
            )
        )
    lowest = min(proposal.confidence, qa.confidence)
    if lowest < threshold:
        items.append(
            Item(
                fingerprint=_fp("low_confidence", str(round(lowest, 2))),
                kind="low_confidence",
                severity=MUST,
                message="We're not fully sure about this design. Please look over the "
                "tables and links before you continue.",
                group_key="design",
                choices=["accept"],
                payload={"confidence": round(lowest, 2), "threshold": threshold},
            )
        )
    for a in built.assumptions:
        items.append(
            Item(
                fingerprint=_fp(a["kind"], a.get("table", ""), a.get("field", ""), a["message"]),
                kind=a["kind"],
                severity=ASSUMED,
                message=a["message"],
                field_id=a.get("field_id"),
                choices=["undo"] if a.get("undoable") else [],
                undoable=bool(a.get("undoable")),
                payload={
                    "table": a.get("table"),
                    "field": a.get("field"),
                    **({"origin": a["origin"], "rule": a["rule"]} if "rule" in a else {}),
                },
            )
        )
    for text in proposal.assumptions:
        items.append(
            Item(
                fingerprint=_fp("ai_assumption", text),
                kind="ai_assumption",
                severity=ASSUMED,
                message=text,
            )
        )
    design.base_items = items
    return design


def map_and_collect(
    document: dict[str, Any],
    plan: dict[str, dict[str, Any]],
    sources: list[SourceInput],
    decisions: dict[str, dict[str, Any]] | None = None,
) -> tuple[SSD, MappingResult]:
    """Step 6: map the source rows into the design and reconcile the numbers."""
    ssd = parse_ssd(document)
    return ssd, run_mapping(ssd, plan, sheets_by_key(sources), decisions)
