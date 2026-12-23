"""The generation pipeline as plain functions (spec section 7, steps 2 to 7).

``propose_and_check`` and ``map_and_collect`` know nothing about Celery, HTTP or the
database, so the background job and the evaluation set run exactly the same code. The job
(``tasks.py``) adds persistence, stages and notifications around them.
"""

import hashlib
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.conf import settings

from apps.ai.client import UsageSink, ask_json
from apps.ai.explain import (
    EXPLAIN_JSON_SCHEMA,
    EXPLAIN_SYSTEM,
    ExplainReport,
    explain_prompt,
    mismatch_cases,
)
from apps.ai.formula_rules import apply_explanation
from apps.ai.investigate import CHECK_PLAN_JSON_SCHEMA, CheckPlan, Investigator
from apps.ai.prompts import (
    CODES_SYSTEM,
    INVESTIGATE_SYSTEM,
    PROPOSAL_SYSTEM,
    QA_INVESTIGATE_SYSTEM,
    QA_SYSTEM,
    business_payload,
    codes_prompt,
    design_summary,
    follow_owner_prompt,
    investigate_prompt,
    proposal_again_prompt,
    proposal_prompt,
    qa_investigate_prompt,
    qa_prompt,
    sheet_summary,
)
from apps.ai.proposal import (
    CODES_JSON_SCHEMA,
    PROPOSAL_JSON_SCHEMA,
    CodeLabels,
    Proposal,
    SourceSheet,
    build_ssd,
    missed_sheets,
    unexplained_codes,
    with_code_labels,
)
from apps.ai.providers import JsonRequest, ProviderError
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


logger = logging.getLogger("syntropy.generation")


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
        part_of=sheet.part_of,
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
    payload = build_payload(business, sources)
    source_sheets = [
        _source_sheet(s.file, sheet) for s in sources for sheet in s.sheets if sheet.headers
    ]
    # ADR-34: the design AI checks the whole file before it designs, and cites what it found.
    investigation = _investigate(payload, source_sheets, sink)
    proposal = ask_json(
        JsonRequest(
            purpose="proposal",
            system=PROPOSAL_SYSTEM,
            prompt=proposal_prompt(_with(payload, investigation)),
            schema=PROPOSAL_JSON_SCHEMA,
            max_output_tokens=settings.AI_MAX_OUTPUT_TOKENS,
        ),
        Proposal,
        sink,
    )
    # A sheet of records with no table and no reason is never left out silently: the
    # design is asked for once more, naming those sheets (one more call, only then).
    missed = missed_sheets(proposal, source_sheets) if not proposal.abstain else []
    # A separate list beside a main table may be left out without a reason: it is listed
    # under "What we assumed", but never worth another design call on its own.
    if any(m.part_of is None for m in missed):
        again = _propose_again(
            proposal_again_prompt(_with(payload, investigation), [m.sheet for m in missed]), sink
        )
        better = (
            again is not None
            and not again.abstain
            and again.tables
            and len(missed_sheets(again, source_sheets)) < len(missed)
        )
        if better:
            proposal = again
    design, qa = _check_design(business, payload, proposal, investigation, source_sheets, sink)
    if qa is None or not qa.against_owner:
        return design
    # The review found the design goes against what the owner said in their own words (a
    # list they asked to leave out, a split they asked for): designed once more, told what it
    # missed. The second design is kept when it follows them better.
    try:
        again = _propose_again(
            follow_owner_prompt(_with(payload, investigation), qa.against_owner), sink
        )
        if again is None or again.abstain or not again.tables:
            return design
        second, second_qa = _check_design(
            business, payload, again, investigation, source_sheets, sink
        )
    except ProviderError as exc:
        # The first design stands, with what it missed asked about at review.
        logger.warning("Second design not checked", extra={"error_code": exc.code})
        return design
    better = (
        second.status == "ready"
        and second_qa is not None
        and len(second_qa.against_owner) < len(qa.against_owner)
    )
    return second if better or design.status != "ready" and second.status == "ready" else design


def _with(payload: dict[str, Any], investigation: list[dict[str, Any]]) -> dict[str, Any]:
    return {**payload, "investigation": investigation} if investigation else payload


def _check_design(
    business: BusinessInput,
    payload: dict[str, Any],
    proposal: Proposal,
    investigation: list[dict[str, Any]],
    source_sheets: list[SourceSheet],
    sink: UsageSink,
) -> tuple[Design, QAReport | None]:
    """Steps 4 and 5 for one proposal: build and validate its SSD, then the independent QA
    (None when the design didn't get that far)."""
    threshold = float(settings.AI_REVIEW_CONFIDENCE_THRESHOLD)
    if not proposal.abstain:
        proposal = _label_codes(payload, proposal, source_sheets, sink)
    missed = missed_sheets(proposal, source_sheets) if not proposal.abstain else []
    design = Design(
        status="ready",
        summary=proposal.business_summary,
        proposal=proposal.model_dump(mode="json"),
    )
    if investigation:
        design.proposal["investigation"] = investigation
    if proposal.abstain or not proposal.tables:
        design.status = "needs_info"
        design.reason = proposal.abstain_reason or "The description and files weren't enough."
        return design, None

    built = build_ssd(proposal, source_sheets, currency=business.currency)
    # ADR-34 phase 6: rows a worked-out rule doesn't fit may share a reason (every cancelled
    # order owes nothing). The AI may say so once; code keeps it only if every row agrees.
    explained = _explain(built, source_sheets, business.currency, sink)
    if explained:
        design.proposal["explanations"] = explained
    try:
        parse_ssd(built.document)
    except SSDValidationError as exc:
        design.status = "needs_info"
        design.reason = f"The proposed design didn't pass our checks: {exc.errors[0]['message']}"
        return design, None
    design.document = built.document
    design.plan = built.plan

    summary = design_summary(built.document, built.plan)
    if proposal.left_out_sheets:
        summary["left_out_sheets"] = proposal.left_out_sheets
    # ADR-34 / ADR-05: the QA runs checks of its own. It sees the design and the fact sheet,
    # never the designer's checks or reasoning, so it can't simply agree with them.
    qa_checks = _qa_investigate(payload, summary, source_sheets, sink)
    qa = ask_json(
        JsonRequest(
            purpose="qa",
            system=QA_SYSTEM,
            prompt=qa_prompt(payload, summary, qa_checks),
            schema=QA_JSON_SCHEMA,
            max_output_tokens=8192,  # room for reasoning models
        ),
        QAReport,
        sink,
    )
    design.qa = qa.model_dump(mode="json")
    if qa_checks:
        design.qa["checks"] = qa_checks
    if qa.verdict == "reject":
        design.status = "needs_info"
        design.reason = qa.summary or "Our check found the design wouldn't work."
        return design, qa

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
        if qa_checks and not issue.evidence:
            # The QA checked the file but no check shows this issue: a lower-confidence
            # note, not a question (ADR-34: fewer questions, each with evidence).
            severity = ASSUMED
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
                    **(
                        {"evidence": _evidence(qa_checks, issue.evidence)} if issue.evidence else {}
                    ),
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
    for sheet in missed:
        items.append(
            Item(
                fingerprint=_fp("sheet_left_out", sheet.file, sheet.sheet),
                kind="sheet_left_out",
                severity=ASSUMED,
                message=f"'{sheet.sheet}' in {sheet.file} isn't in your workspace: the design "
                "has no table for it. You can add one later.",
            )
        )
    for text in proposal.left_out_sheets:
        items.append(
            Item(
                fingerprint=_fp("sheet_left_out", text),
                kind="sheet_left_out",
                severity=ASSUMED,
                message=f"Not made into a table: {text}",
            )
        )
    for text in qa.against_owner:
        items.append(
            Item(
                fingerprint=_fp("qa_flag", "owner", text),
                kind="qa_flag",
                severity=MUST,
                message=f"This may not match what you told us: {text}",
                group_key="design",
                choices=["accept"],
                payload={"severity": "warning", "confidence": qa.confidence},
            )
        )
    for text in proposal.owner_requests:
        items.append(
            Item(
                fingerprint=_fp("ai_assumption", "owner", text),
                kind="ai_assumption",
                severity=ASSUMED,
                message=f"You told us: {text}",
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
    return design, qa


def _propose_again(prompt: str, sink: UsageSink) -> Proposal | None:
    try:
        return ask_json(
            JsonRequest(
                purpose="proposal",
                system=PROPOSAL_SYSTEM,
                prompt=prompt,
                schema=PROPOSAL_JSON_SCHEMA,
                max_output_tokens=settings.AI_MAX_OUTPUT_TOKENS,
            ),
            Proposal,
            sink,
        )
    except ProviderError as exc:
        if exc.code == "budget_exceeded":
            raise
        logger.warning("Second design skipped", extra={"error_code": exc.code})
        return None


def _label_codes(
    payload: dict[str, Any], proposal: Proposal, sheets: list[SourceSheet], sink: UsageSink
) -> Proposal:
    """Codes such as "p" and "un" that the design left without a plain label: asked about
    once, with the owner's own words. A code whose meaning isn't clear stays as written."""
    codes = unexplained_codes(proposal, sheets)
    if not codes:
        return proposal
    try:
        answer = ask_json(
            JsonRequest(
                purpose="codes",
                system=CODES_SYSTEM,
                prompt=codes_prompt(payload, codes),
                schema=CODES_JSON_SCHEMA,
                max_output_tokens=8192,
            ),
            CodeLabels,
            sink,
        )
    except ProviderError as exc:
        if exc.code == "budget_exceeded":
            raise
        logger.warning("Code labels skipped", extra={"error_code": exc.code})
        return proposal
    return with_code_labels(proposal, answer.codes)


def _investigate(
    payload: dict[str, Any], sheets: list[SourceSheet], sink: UsageSink
) -> list[dict[str, Any]]:
    """The design AI's read-only checks (ADR-34): up to AI_INVESTIGATION_ROUNDS rounds."""
    rounds = settings.AI_INVESTIGATION_ROUNDS
    if rounds <= 0 or not sheets:
        return []
    investigator = Investigator(sheets)
    transcript: list[dict[str, Any]] = []
    for n in range(1, rounds + 1):
        try:
            plan = ask_json(
                JsonRequest(
                    purpose="investigate",
                    system=INVESTIGATE_SYSTEM,
                    prompt=investigate_prompt(payload, transcript, n, rounds),
                    schema=CHECK_PLAN_JSON_SCHEMA,
                    max_output_tokens=8192,
                ),
                CheckPlan,
                sink,
            )
        except ProviderError as exc:
            if exc.code == "budget_exceeded":
                raise
            # Checks help but aren't needed: design with what was found so far.
            logger.warning("Investigation stopped", extra={"error_code": exc.code})
            break
        if not plan.checks:
            break
        transcript.append(
            {
                "round": n,
                "checks": [c.model_dump(mode="json", exclude_none=True) for c in plan.checks],
                "answers": investigator.run(list(plan.checks)),
            }
        )
        if plan.done:
            break
    return transcript


def _qa_investigate(
    payload: dict[str, Any], design: dict[str, Any], sheets: list[SourceSheet], sink: UsageSink
) -> list[dict[str, Any]]:
    """The QA AI's own round of read-only checks (ADR-34, ADR-05)."""
    if settings.AI_INVESTIGATION_ROUNDS <= 0 or not sheets:
        return []
    try:
        plan = ask_json(
            JsonRequest(
                purpose="qa_investigate",
                system=QA_INVESTIGATE_SYSTEM,
                prompt=qa_investigate_prompt(payload, design),
                schema=CHECK_PLAN_JSON_SCHEMA,
                max_output_tokens=8192,
            ),
            CheckPlan,
            sink,
        )
    except ProviderError as exc:
        if exc.code == "budget_exceeded":
            raise
        logger.warning("QA checks stopped", extra={"error_code": exc.code})
        return []
    if not plan.checks:
        return []
    answers = Investigator(sheets).run(list(plan.checks))
    checks = {c.id: c.model_dump(mode="json", exclude_none=True) for c in plan.checks}
    return [{**checks.get(a["id"], {}), **a} for a in answers]


def _explain(built, sheets: list[SourceSheet], currency: str, sink: UsageSink):
    """One AI call for every AI rule the file's rows contradict; each corrected rule is
    checked by code on every row before it replaces the question (ADR-34 phase 6)."""
    flags = [f for f in built.flags if f.get("kind") == "rule_mismatch" and f.get("sheet")]
    if not flags or not settings.AI_EXPLAIN_MISMATCHES:
        return []
    cases = mismatch_cases(flags, sheets)
    if not cases:
        return []
    try:
        report = ask_json(
            JsonRequest(
                purpose="explain",
                system=EXPLAIN_SYSTEM,
                prompt=explain_prompt(cases),
                schema=EXPLAIN_JSON_SCHEMA,
                max_output_tokens=8192,
            ),
            ExplainReport,
            sink,
        )
    except ProviderError as exc:
        if exc.code == "budget_exceeded":
            raise
        # Explanations help but aren't needed: the owner is asked, as before.
        logger.warning("Explanations skipped", extra={"error_code": exc.code})
        return []
    by_id = {c["id"]: flags[n] for n, c in enumerate(cases)}
    transcript = []
    for explanation in report.explanations:
        flag = by_id.pop(explanation.id, None)
        if flag is None or not explanation.formula:
            continue
        kept = apply_explanation(
            built.document,
            built.plan,
            sheets,
            flag,
            explanation.formula,
            explanation.reason,
            currency=currency,
        )
        if kept is not None:
            built.assumptions.append(kept)
            built.flags.remove(flag)
        transcript.append(
            {
                "id": explanation.id,
                "field": f"{flag['table']}.{flag['field']}",
                "formula": explanation.formula,
                "reason": explanation.reason,
                "kept": kept is not None,
            }
        )
    return transcript


def _evidence(checks: list[dict[str, Any]], ids: list[str]) -> list[dict[str, Any]]:
    by_id = {c.get("id"): c for c in checks}
    return [by_id[i] for i in ids if i in by_id][:5]


def map_and_collect(
    document: dict[str, Any],
    plan: dict[str, dict[str, Any]],
    sources: list[SourceInput],
    decisions: dict[str, dict[str, Any]] | None = None,
) -> tuple[SSD, MappingResult]:
    """Step 6: map the source rows into the design and reconcile the numbers."""
    ssd = parse_ssd(document)
    return ssd, run_mapping(ssd, plan, sheets_by_key(sources), decisions)
