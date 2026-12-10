"""The evaluation set: messy spreadsheets with hand-built answers (spec section 21).

Each case in ``cases/<slug>/case.json`` has the owner's description, the files (CSV in
``files/``, or an Excel workbook described inline and built at run time), the expected
tables, fields, links, record counts, money totals and review items, and a *gold proposal*:
the answer a perfect model would give.

``run_eval`` runs every case through exactly the pipeline the generation job uses, and
scores the result on five things: tables, fields (with types), relationships, reconciliation
(counts and totals) and review items raised. With ``provider="gold"`` the model is replaced
by the gold proposal, which checks the deterministic code end to end in CI; with
``provider="gemini"`` (or any configured provider) it scores the real model. No database is
touched.
"""

import io
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from apps.ai.client import UsageSink
from apps.ai.providers import FakeProvider, ProviderError, override_provider
from apps.ingestion.parsing import read_file
from apps.ingestion.pipeline import BusinessInput, SourceInput, map_and_collect, propose_and_check
from apps.ingestion.profiling import split_sheet

CASES_DIR = Path(__file__).resolve().parent / "cases"
METRICS = ("tables", "fields", "relationships", "reconciliation", "review_items")


def load_cases(only: list[str] | None = None) -> list[dict[str, Any]]:
    cases = []
    for path in sorted(CASES_DIR.glob("*/case.json")):
        slug = path.parent.name
        if only and slug not in only and not any(slug.startswith(o) for o in only):
            continue
        case = json.loads(path.read_text(encoding="utf-8"))
        case["slug"] = slug
        case["dir"] = path.parent
        cases.append(case)
    return cases


def build_workbook(spec: dict[str, Any]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in spec["sheets"].items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(
                [
                    datetime.fromisoformat(c["date"]) if isinstance(c, dict) and "date" in c else c
                    for c in row
                ]
            )
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def case_files(case: dict[str, Any]) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    workbook = case.get("workbook")
    if workbook:
        files[workbook["name"]] = build_workbook(workbook)
    for name in case.get("files", []):
        if name in files:
            continue
        files[name] = (case["dir"] / "files" / name).read_bytes()
    return files


def case_sources(case: dict[str, Any]) -> list[SourceInput]:
    sources = []
    for name, data in case_files(case).items():
        sheets = [split_sheet(s) for s in read_file(name, data)]
        sources.append(SourceInput(file=name, sheets=[s for s in sheets if s.rows]))
    return sources


def case_business(case: dict[str, Any]) -> BusinessInput:
    b = case["business"]
    return BusinessInput(
        name=b["name"],
        business_type=b.get("business_type", ""),
        description=b.get("description", ""),
        quick_facts=b.get("quick_facts", []),
        currency=b.get("currency", "NGN"),
    )


# --- Scoring --------------------------------------------------------------------------------


def _norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()
    words = [
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in text.split()
    ]
    return " ".join(words)


def _names(expected: dict[str, Any]) -> set[str]:
    return {_norm(expected["label"]), *(_norm(a) for a in expected.get("aliases", []))}


# Words too general to say two names mean the same thing.
_GENERIC = {"record", "entry", "item", "list", "detail", "info", "data", "table", "log", "book"}


def _words(names: set[str]) -> set[str]:
    return {w for n in names for w in n.split() if w not in _GENERIC and len(w) > 2}


def _close(names: set[str], label: str) -> bool:
    """A different but clearly related name, such as "Credit transactions" for "Credit sales"."""
    return bool(_words(names) & _words({_norm(label)}))


def _f1(matched: int, expected: int, produced: int) -> float:
    if expected == 0 and produced == 0:
        return 1.0
    if matched == 0:
        return 0.0
    precision, recall = matched / produced, matched / expected
    return round(2 * precision * recall / (precision + recall), 3)


@dataclass
class CaseResult:
    slug: str
    title: str
    status: str
    reason: str = ""
    scores: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    must_decide: int = 0
    assumed: int = 0
    tables: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    seconds: float = 0.0  # the whole case, start to finish
    ai_seconds: float = 0.0  # waiting for the AI's answers
    waited_seconds: float = 0.0  # pausing before retries
    calls: int = 0
    retries: int = 0

    @property
    def overall(self) -> float:
        return round(sum(self.scores.get(m, 0.0) for m in METRICS) / len(METRICS), 3)


def score_case(case, document, mapping, items) -> tuple[dict[str, float], list[str]]:
    expected = case["expected"]
    notes: list[str] = []
    tables = document["tables"]

    # Tables: each expected table matched to at most one produced table, by label or alias,
    # then (second pass) by a shared meaningful word when exactly one unmatched table has it.
    matched: dict[str, dict[str, Any]] = {}
    for exp in expected["tables"]:
        names = _names(exp)
        for t in tables:
            if t["id"] in {m["id"] for m in matched.values()}:
                continue
            if _norm(t["label"]) in names:
                matched[exp["label"]] = t
                break
    for exp in expected["tables"]:
        if exp["label"] in matched:
            continue
        used = {m["id"] for m in matched.values()}
        close = [t for t in tables if t["id"] not in used and _close(_names(exp), t["label"])]
        if len(close) == 1:
            matched[exp["label"]] = close[0]
            notes.append(f"Table {exp['label']} matched by a similar name: {close[0]['label']}")
        else:
            notes.append(f"Missing table: {exp['label']}")
    extra = [t["label"] for t in tables if t["id"] not in {m["id"] for m in matched.values()}]
    if extra:
        notes.append(f"Extra tables: {', '.join(extra)}")
    table_score = _f1(len(matched), len(expected["tables"]), len(tables))

    # Fields: per matched table, expected fields found by label/alias, with the right type.
    found = right_type = total = 0
    columns = {m["field"]: m["column"] for m in document.get("source_mappings", [])}
    for exp in expected["tables"]:
        total += len(exp["fields"])
        t = matched.get(exp["label"])
        if t is None:
            continue
        for ef in exp["fields"]:
            names = _names(ef)
            hit = next(
                (
                    f
                    for f in t["fields"]
                    if _norm(f["label"]) in names
                    or (columns.get(f["id"]) and _norm(columns[f["id"]]) in names)
                ),
                None,
            )
            if hit is None and _norm(ef["label"]) == "name":
                # "Name" is the record's title, whatever the model called it.
                hit = next((f for f in t["fields"] if f.get("display_role") == "title"), None)
            if hit is None:
                close = [f for f in t["fields"] if _close(names, f["label"])]
                if len(close) == 1:
                    hit = close[0]
                    notes.append(
                        f"Field {exp['label']}.{ef['label']} matched by a similar name: "
                        f"{hit['label']}"
                    )
            if hit is None:
                notes.append(f"Missing field: {exp['label']}.{ef['label']}")
                continue
            found += 1
            types = ef["type"] if isinstance(ef["type"], list) else [ef["type"]]
            if hit["type"] not in types:
                notes.append(
                    f"Type of {exp['label']}.{ef['label']}: got {hit['type']}, "
                    f"expected {' or '.join(types)}"
                )
            elif "unique" in ef and bool(hit.get("unique")) != ef["unique"]:
                # Database integrity: identifiers unique, shared values (places, classes) not.
                notes.append(
                    f"Unique rule of {exp['label']}.{ef['label']}: got "
                    f"{bool(hit.get('unique'))}, expected {ef['unique']}"
                )
            elif "rule" in ef and (hit.get("rule") or {}).get("kind") != ef["rule"]:
                # Worked-out values (ADR-32): the file's formula or a checked rule is kept.
                got = (hit.get("rule") or {}).get("kind") or "typed in"
                notes.append(
                    f"Worked-out rule of {exp['label']}.{ef['label']}: got {got}, "
                    f"expected {ef['rule']}"
                )
            else:
                right_type += 1
    field_score = round((found + right_type) / (2 * total), 3) if total else 1.0

    # Relationships: (from, to) pairs between matched tables.
    ids = {t["id"]: label for label, t in matched.items()}
    produced = {
        (ids.get(r["from_table"]), ids.get(r["to_table"])) for r in document["relationships"]
    }
    wanted = {(r["from"], r["to"]) for r in expected["relationships"]}
    for pair in wanted - produced:
        notes.append(f"Missing link: {pair[0]} -> {pair[1]}")
    # A receipt's items (ADR-31): the link must be marked as lines, or not, as expected.
    lines = {
        (ids.get(r["from_table"]), ids.get(r["to_table"])): bool(r.get("lines"))
        for r in document["relationships"]
    }
    for r in expected["relationships"]:
        pair = (r["from"], r["to"])
        if pair in lines and lines[pair] != bool(r.get("lines")):
            produced.discard(pair)
            notes.append(
                f"Link {pair[0]} -> {pair[1]}: lines {lines[pair]}, expected {bool(r.get('lines'))}"
            )
    rel_score = _f1(len(wanted & produced), len(wanted), len(document["relationships"]))

    # Reconciliation: record counts and money totals equal the hand-computed answers.
    checks = correct = 0
    counts = mapping.counts()
    for label, count in expected["counts"].items():
        checks += 1
        t = matched.get(label)
        got = counts.get(t["id"]) if t else None
        if got == count:
            correct += 1
        else:
            notes.append(f"Count of {label}: got {got}, expected {count}")
    for total_spec in expected["totals"]:
        checks += 1
        t = matched.get(total_spec["table"])
        exp_table = next(e for e in expected["tables"] if e["label"] == total_spec["table"])
        exp_field = next(
            (f for f in exp_table["fields"] if f["label"] == total_spec["field"]),
            {"label": total_spec["field"]},
        )
        names = _names(exp_field)
        got = None
        if t is not None:
            fld = next(
                (
                    f
                    for f in t["fields"]
                    if _norm(f["label"]) in names
                    or (columns.get(f["id"]) and _norm(columns[f["id"]]) in names)
                ),
                None,
            )
            entry = next(
                (
                    r
                    for r in mapping.reconciliation
                    if r["kind"] == "total" and fld and r.get("field_id") == fld["id"]
                ),
                None,
            )
            got = entry["imported"] if entry else None
        if got == total_spec["value"]:
            correct += 1
        else:
            notes.append(
                f"Total of {total_spec['table']}.{total_spec['field']}: got {got}, "
                f"expected {total_spec['value']}"
            )
    recon_score = round(correct / checks, 3) if checks else 1.0

    # Review items: every expected kind raised at least as often as expected.
    raised: dict[str, int] = {}
    for item in items:
        if item.severity == "must_decide":
            raised[item.kind] = raised.get(item.kind, 0) + 1
    wanted_items = expected.get("review_items", {})
    if wanted_items:
        hits = 0
        for kind, n in wanted_items.items():
            if raised.get(kind, 0) >= n:
                hits += 1
            else:
                notes.append(f"Review items '{kind}': got {raised.get(kind, 0)}, expected {n}+")
        review_score = round(hits / len(wanted_items), 3)
    else:
        review_score = 1.0
    return (
        {
            "tables": table_score,
            "fields": field_score,
            "relationships": rel_score,
            "reconciliation": recon_score,
            "review_items": review_score,
        },
        notes,
    )


def run_case(case: dict[str, Any], provider_name: str) -> CaseResult:
    started = time.monotonic()
    result = CaseResult(slug=case["slug"], title=case["title"], status="error")
    try:
        return _run_case(case, provider_name, result)
    finally:
        result.seconds = round(time.monotonic() - started, 1)


def _run_case(case: dict[str, Any], provider_name: str, result: CaseResult) -> CaseResult:
    sources = case_sources(case)
    business = case_business(case)
    sink = UsageSink()
    try:
        if provider_name == "gold":
            with override_provider(
                FakeProvider({"proposal": case["gold_proposal"]}, model="fake-model")
            ):
                design = propose_and_check(business, sources, sink)
        else:
            design = propose_and_check(business, sources, sink)
    except ProviderError as exc:
        result.reason = f"{exc.code}: {exc}"
        result.scores = dict.fromkeys(METRICS, 0.0)
        return result
    finally:
        result.input_tokens, result.output_tokens = sink.input_tokens, sink.output_tokens
        result.cost_usd = sink.cost
        result.ai_seconds = round(sink.ai_ms / 1000, 1)
        result.waited_seconds = round(sink.waited_seconds, 1)
        result.calls, result.retries = sink.calls, sink.retries

    result.status = design.status
    if design.status != "ready":
        result.reason = design.reason
        result.scores = dict.fromkeys(METRICS, 0.0)
        return result
    _ssd, mapping = map_and_collect(design.document, design.plan, sources)
    items = design.base_items + mapping.items
    result.tables = [t["label"] for t in design.document["tables"]]
    result.scores, result.notes = score_case(case, design.document, mapping, items)
    result.must_decide = sum(1 for i in items if i.severity == "must_decide")
    result.assumed = len(items) - result.must_decide
    return result


def run_eval(
    provider_name: str = "gold", only: list[str] | None = None, progress=None
) -> list[CaseResult]:
    results = []
    for case in load_cases(only):
        results.append(run_case(case, provider_name))
        if progress:
            progress(results[-1])
    return results


def summary(results: list[CaseResult]) -> dict[str, float]:
    if not results:
        return {}
    out = {m: round(sum(r.scores.get(m, 0) for r in results) / len(results), 3) for m in METRICS}
    out["overall"] = round(sum(r.overall for r in results) / len(results), 3)
    return out


def markdown_report(results: list[CaseResult], *, provider: str, models: str) -> str:
    totals = summary(results)
    cost = sum((r.cost_usd for r in results), Decimal(0))
    seconds = sum(r.seconds for r in results)
    ai = sum(r.ai_seconds for r in results)
    waited = sum(r.waited_seconds for r in results)
    lines = [
        f"# Evaluation set results: {provider}",
        "",
        f"Run {datetime.now():%d %b %Y %H:%M}. Models: {models}. "
        f"Cases: {len(results)}. AI cost: ${cost:.4f}.",
        "",
        f"Time: {_duration(seconds)} in all: {_duration(ai)} waiting for the AI's answers, "
        f"{_duration(waited)} pausing before {sum(r.retries for r in results)} retries, and "
        f"{_duration(max(0.0, seconds - ai - waited))} in Syntropy's own code. "
        f"{sum(r.calls for r in results)} AI calls.",
        "",
        "| Case | Status | Tables | Fields | Links | Reconciliation | Review items | Overall | "
        "Must decide | Time | AI calls |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        s = r.scores
        lines.append(
            f"| {r.slug} | {r.status} | {s.get('tables', 0):.2f} | {s.get('fields', 0):.2f} | "
            f"{s.get('relationships', 0):.2f} | {s.get('reconciliation', 0):.2f} | "
            f"{s.get('review_items', 0):.2f} | **{r.overall:.2f}** | {r.must_decide} | "
            f"{_duration(r.seconds)} | {r.calls} |"
        )
    lines.append(
        f"| **All** | | {totals.get('tables', 0):.2f} | {totals.get('fields', 0):.2f} | "
        f"{totals.get('relationships', 0):.2f} | {totals.get('reconciliation', 0):.2f} | "
        f"{totals.get('review_items', 0):.2f} | **{totals.get('overall', 0):.2f}** | | "
        f"{_duration(seconds)} | {sum(r.calls for r in results)} |"
    )
    lines += ["", "## Notes per case", ""]
    for r in results:
        lines.append(f"**{r.slug}** ({r.title}): tables {', '.join(r.tables) or 'none'}.")
        if r.reason:
            lines.append(f"- {r.reason}")
        for note in r.notes:
            lines.append(f"- {note}")
        if not r.reason and not r.notes:
            lines.append("- Everything matched.")
        if r.calls:
            lines.append(
                f"- Time: {_duration(r.seconds)} ({_duration(r.ai_seconds)} for {r.calls} AI "
                f"calls, {_duration(r.waited_seconds)} pausing before {r.retries} retries)."
            )
        lines.append("")
    return "\n".join(lines)


def _duration(seconds: float) -> str:
    """12.3 -> "12s", 135 -> "2m 15s"."""
    whole = round(seconds)
    return f"{whole // 60}m {whole % 60:02d}s" if whole >= 60 else f"{whole}s"
