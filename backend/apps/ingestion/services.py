"""Generation jobs and the review workflow (spec sections 7 and 17).

``start_generation`` checks consent, inputs and limits and queues the job; ``run_job`` runs
the five stages; ``refresh_mapping`` re-runs matching after every decision or structure
edit; ``resolve_items`` and ``edit_structure`` apply the owner's review choices.
"""

import logging
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.ai.client import BudgetExceeded, UsageSink
from apps.ai.providers import BadOutput, ProviderError, RateLimited
from apps.schema_registry import registry
from apps.schema_registry.ssd import SSDValidationError, make_machine_key
from apps.schema_registry.ssd.models import LogicalType
from apps.tenancy.models import Workspace

from .mapping import ASSUMED, MUST, Item, MappingResult
from .models import BusinessProfile, GenerationJob, ReviewItem, SourceFile
from .parsing import UnreadableFile
from .pipeline import BusinessInput, SourceInput, map_and_collect, propose_and_check
from .uploads import load_source

logger = logging.getLogger("syntropy.generation")


class GenerationConflict(ValidationError):
    default_code = "generation_running"


# --- Starting -------------------------------------------------------------------------------


def profile_for(workspace: Workspace) -> BusinessProfile:
    profile, _ = BusinessProfile.objects.get_or_create(workspace=workspace)
    return profile


def start_generation(workspace: Workspace, user) -> GenerationJob:
    profile = profile_for(workspace)
    if profile.consent_at is None:
        raise ValidationError({"consent": ["Please agree to what we send to the AI first."]})
    if workspace.status != Workspace.Status.SETUP:
        raise ValidationError({"non_field": ["This workspace is already set up."]})
    files = list(
        SourceFile.objects.filter(
            workspace=workspace,
            status=SourceFile.Status.READY,
            purpose=SourceFile.Purpose.ONBOARDING,
        )
    )
    files = [f for f in files if f.included_sheets]
    if not files and not profile.no_files:
        raise ValidationError(
            {"files": ["Add at least one file, or choose “I don't have files yet”."]}
        )
    if not files and len(profile.description.strip()) < 20:
        raise ValidationError(
            {"description": ["Tell us a little more about the business so we can design it."]}
        )
    since = timezone.now() - timedelta(days=1)
    recent = GenerationJob.objects.filter(workspace=workspace, created_at__gte=since).count()
    if recent >= settings.GENERATION_JOBS_PER_DAY:
        raise ValidationError(
            {"non_field": ["You've built this workspace many times today. Try again tomorrow."]}
        )
    try:
        with transaction.atomic():
            job = GenerationJob.objects.create(workspace=workspace, created_by=user)
            if not profile.no_files:
                job.source_files.set(files)
            profile.step = BusinessProfile.Step.GENERATING
            profile.save(update_fields=["step", "updated_at"])
    except IntegrityError:
        raise GenerationConflict(
            {"non_field": ["Your workspace is already being built."]}
        ) from None
    enqueue(job)
    return job


def enqueue(job: GenerationJob) -> None:
    from .tasks import run_generation

    args = (str(job.workspace_id), str(job.id))

    def send() -> None:
        try:
            run_generation.delay(*args)
        except Exception:
            # The queue (Redis) is down: run it in this process rather than strand the job.
            logger.exception("Couldn't queue the generation job; running it now")
            run_generation.apply(args=args)

    transaction.on_commit(send)


def retry_generation(job: GenerationJob, user) -> GenerationJob:
    if job.status not in (GenerationJob.Status.FAILED, GenerationJob.Status.NEEDS_INFO):
        raise ValidationError({"non_field": ["Only a failed build can be tried again."]})
    return start_generation(job.workspace, user)


# --- Running --------------------------------------------------------------------------------

STAGES = [s.value for s in GenerationJob.Stage]


def _set_stage(job: GenerationJob, stage: str, message: str | None = None) -> None:
    job.stage = stage
    if message is not None:
        job.stage_messages = {**job.stage_messages, stage: message}
    job.save(update_fields=["stage", "stage_messages"])


def _fail(job: GenerationJob, *, status: str, code: str, message: str) -> None:
    job.status = status
    job.error_stage = job.stage
    job.error_code = code
    job.error_message = message[:500]
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "error_stage", "error_code", "error_message", "finished_at"])
    profile = profile_for(job.workspace)
    profile.step = BusinessProfile.Step.REVIEW
    profile.save(update_fields=["step", "updated_at"])


def load_sources(job: GenerationJob) -> list[SourceInput]:
    return [load_source(f) for f in job.source_files.filter(status=SourceFile.Status.READY)]


def business_input(workspace: Workspace) -> BusinessInput:
    profile = profile_for(workspace)
    return BusinessInput(
        name=workspace.name,
        business_type=profile.business_type,
        description=profile.description,
        quick_facts=list(profile.quick_facts or []),
        currency=workspace.currency,
    )


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def run_job(job: GenerationJob) -> GenerationJob:
    """Run every stage. Safe to call again for the same job: it starts the stages over."""
    if job.status not in (GenerationJob.Status.QUEUED, GenerationJob.Status.RUNNING):
        return job
    job.status = GenerationJob.Status.RUNNING
    job.attempts += 1
    job.started_at = job.started_at or timezone.now()
    job.stage_messages = {}
    job.error_code = job.error_message = job.error_stage = ""
    job.save()
    sink = UsageSink(workspace=job.workspace, job=job)

    try:
        # 1. Reading your files
        _set_stage(job, GenerationJob.Stage.READING)
        sources = load_sources(job)
        rows = sum(len(s.rows) for src in sources for s in src.sheets)
        _set_stage(
            job,
            GenerationJob.Stage.READING,
            f"Read {_plural(rows, 'row')} from {_plural(len(sources), 'file')}"
            if sources
            else "No files: building from your description",
        )

        # 2. Understanding your business  3. Checking the design
        _set_stage(job, GenerationJob.Stage.UNDERSTANDING)
        design = propose_and_check(business_input(job.workspace), sources, sink)
        _record_usage(job, sink)
        job.summary = design.summary[:500]
        job.proposal = design.proposal
        job.qa_report = design.qa
        if design.status != "ready":
            job.save(update_fields=["summary", "proposal", "qa_report"])
            _fail(
                job,
                status=GenerationJob.Status.NEEDS_INFO,
                code="needs_info",
                message=design.reason,
            )
            return job
        tables = design.document["tables"]
        _set_stage(
            job,
            GenerationJob.Stage.UNDERSTANDING,
            "Found " + _join_words([t["label"].lower() for t in tables]),
        )
        _set_stage(job, GenerationJob.Stage.CHECKING)
        job.plan = design.plan
        job.base_items = [asdict(i) for i in design.base_items]
        if job.draft_id:
            registry.update_draft(job.draft, design.document)
        else:
            job.draft = registry.create_draft(
                job.workspace, design.document, created_by=job.created_by
            )
        job.save(update_fields=["summary", "proposal", "qa_report", "plan", "base_items", "draft"])
        links = len(design.document["relationships"])
        _set_stage(
            job,
            GenerationJob.Stage.CHECKING,
            f"Checked {_plural(len(tables), 'table')} and {_plural(links, 'link')}",
        )

        # 4. Matching your records
        _set_stage(job, GenerationJob.Stage.MATCHING)
        refresh_mapping(job, sources=sources)
        _set_stage(
            job,
            GenerationJob.Stage.MATCHING,
            f"Matched {job.rows_matched:,} of {_plural(job.rows_read, 'row')}"
            if job.rows_read
            else "Your tables are ready for records",
        )

        # 5. Ready for your review
        must = job.review_items.filter(
            current=True, status=ReviewItem.Status.OPEN, severity=MUST
        ).count()
        _set_stage(
            job,
            GenerationJob.Stage.READY,
            f"{_plural(must, 'thing')} need{'s' if must == 1 else ''} your decision"
            if must
            else "Nothing needs your decision",
        )
        job.status = GenerationJob.Status.READY
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "finished_at"])
        profile = profile_for(job.workspace)
        profile.step = BusinessProfile.Step.DONE
        profile.save(update_fields=["step", "updated_at"])
        _notify_ready(job)
        return job
    except BudgetExceeded as exc:
        _record_usage(job, sink)
        _fail(job, status=GenerationJob.Status.FAILED, code=exc.code, message=str(exc))
    except ProviderError as exc:
        _record_usage(job, sink)
        logger.warning(
            "Generation failed at the AI provider",
            extra={"error_code": exc.code, "error": str(exc)[:300]},
        )
        _fail(job, status=GenerationJob.Status.FAILED, code=exc.code, message=provider_message(exc))
    except UnreadableFile as exc:
        _fail(job, status=GenerationJob.Status.FAILED, code="unreadable_file", message=str(exc))
    except SSDValidationError as exc:
        _fail(
            job,
            status=GenerationJob.Status.NEEDS_INFO,
            code="invalid_design",
            message=f"The design didn't pass our checks: {exc.errors[0]['message']}",
        )
    return job


def provider_message(exc: ProviderError) -> str:
    """What the owner sees when the AI provider fails: busy, out of quota, or misconfigured."""
    if isinstance(exc, RateLimited):
        return (
            "Our AI service has reached its usage limit for now. Please try again later; "
            "nothing you entered is lost."
        )
    if isinstance(exc, BadOutput):
        return (
            "Our AI service sent back an incomplete answer. Please try again; nothing you "
            "entered is lost."
        )
    if exc.retryable:
        return (
            "Our AI service is busy right now (this happens at peak times). Please try again "
            "in a few minutes; nothing you entered is lost."
        )
    return (
        "Our AI service turned the request down, which usually means its settings need a "
        "look (the model name or API key). Nothing you entered is lost."
    )


def _record_usage(job: GenerationJob, sink: UsageSink) -> None:
    job.input_tokens = sink.input_tokens
    job.output_tokens = sink.output_tokens
    job.cost_usd = sink.cost
    job.save(update_fields=["input_tokens", "output_tokens", "cost_usd"])


def _join_words(words: list[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


def _notify_ready(job: GenerationJob) -> None:
    from apps.notifications.email import send_workspace_ready
    from apps.notifications.models import Notification

    user = job.created_by
    if user is None:
        return
    path = f"/w/{job.workspace.slug}/review"
    Notification.objects.create(
        user=user,
        workspace=job.workspace,
        kind="workspace_ready",
        title=f"{job.workspace.name} is ready for your review",
        body=job.stage_messages.get("ready", ""),
        link=path,
    )
    if user.email:
        send_workspace_ready(
            user=user,
            workspace=job.workspace,
            workspace_url=f"{settings.FRONTEND_URL}{path}",
        )


# --- Mapping and review ---------------------------------------------------------------------


def require_reviewable(job: GenerationJob) -> None:
    """Decisions and structure edits stop once activation starts: what was imported must
    be exactly what the owner saw."""
    if job.workspace.status != Workspace.Status.SETUP or job.activation_status in (
        "queued",
        "running",
        "done",
    ):
        raise ValidationError(
            {"non_field": ["This workspace is being activated, so the review can't change."]}
        )


def decisions_for(job: GenerationJob) -> dict[str, dict[str, Any]]:
    return {
        fp: resolution
        for fp, resolution in job.review_items.filter(
            status=ReviewItem.Status.RESOLVED
        ).values_list("fingerprint", "resolution")
        if resolution
    }


@transaction.atomic
def refresh_mapping(
    job: GenerationJob, *, sources: list[SourceInput] | None = None
) -> MappingResult | None:
    """Re-run mapping with the owner's decisions and bring the review items up to date.

    Returns the mapping result, which activation imports."""
    if job.draft_id is None:
        return None
    if sources is None:
        sources = load_sources(job)
    decisions = decisions_for(job)
    document = registry.to_document(job.draft)
    ssd, result = map_and_collect(document, job.plan, sources, decisions)
    relaxed = relax_repeated_unique(document, ssd, result)
    if relaxed:
        # The design said "no two the same", but the owner's own records repeat: their
        # records win (a unique field would refuse them at activation).
        job.draft = registry.update_draft(job.draft, document)
        job.base_items = [*job.base_items, *(asdict(i) for i in relaxed)]
        job.save(update_fields=["base_items"])
    items = [Item(**i) for i in job.base_items] + result.items
    _sync_items(job, items)
    job.reconciliation = result.reconciliation
    job.table_counts = result.counts()
    job.rows_read = result.rows_read
    job.rows_matched = result.rows_matched
    job.save(update_fields=["reconciliation", "table_counts", "rows_read", "rows_matched"])
    return result


def relax_repeated_unique(document: dict[str, Any], ssd, result: MappingResult) -> list[Item]:
    """Unmark unique fields whose values repeat in the owner's files. Changes ``document``.

    Returns one assumption per field, saying which value repeated and where."""
    from apps.storage.values import unique_key

    items: list[Item] = []
    for table in ssd.tables:
        staged = result.tables.get(table.id)
        if staged is None:
            continue
        for f in table.fields:
            if not f.unique or f.type == "reference":
                continue
            seen: dict[str, Any] = {}
            repeated = None
            for record in staged.records.values():
                value = record.values.get(f.id)
                if value is None:
                    continue
                key = unique_key(f, value)
                if key in seen:
                    repeated = (value, seen[key], record)
                    break
                seen[key] = record
            if repeated is None:
                continue
            for tdoc in document["tables"]:
                for fdoc in tdoc["fields"]:
                    if fdoc["id"] == f.id:
                        fdoc["unique"] = False
            value, first, second = repeated
            rows = sorted({*first.source_rows[:1], *second.source_rows[:1]})
            where = f" (rows {rows[0]} and {rows[1]})" if len(rows) == 2 else ""
            items.append(
                Item(
                    fingerprint=f"unique_relaxed|{f.id}",
                    kind="unique_relaxed",
                    severity=ASSUMED,
                    message=f"Let {table.label} share the same {f.label.lower()}, because "
                    f"'{value}' appears more than once in your file{where}.",
                    table_id=table.id,
                    field_id=f.id,
                    payload={"table": table.label, "field": f.label},
                )
            )
    return items


def _sync_items(job: GenerationJob, items: list[Item]) -> None:
    existing = {i.fingerprint: i for i in job.review_items.all()}
    seen: set[str] = set()
    to_create: list[ReviewItem] = []
    for item in items:
        if item.fingerprint in seen:
            continue
        seen.add(item.fingerprint)
        fields = {
            "kind": item.kind,
            "severity": item.severity,
            "group_key": item.group_key[:120],
            "message": item.message[:500],
            "table_id": item.table_id or "",
            "field_id": item.field_id or "",
            "source_file": item.source_file or "",
            "source_sheet": item.source_sheet or "",
            "source_row": item.source_row,
            "choices": item.choices,
            "payload": item.payload,
            "undoable": item.undoable,
            "current": True,
        }
        row = existing.get(item.fingerprint)
        if row is None:
            to_create.append(
                ReviewItem(workspace=job.workspace, job=job, fingerprint=item.fingerprint, **fields)
            )
        else:
            for name, value in fields.items():
                setattr(row, name, value)
            row.save(update_fields=list(fields))
    ReviewItem.objects.bulk_create(to_create)
    # Items no re-run produces any more (the problem went away) stay for history.
    job.review_items.exclude(fingerprint__in=seen).filter(current=True).update(current=False)


def resolve_items(job: GenerationJob, user, decisions: list[dict[str, Any]]) -> int:
    """Apply batch (by group) and per-item decisions, then re-run mapping.

    Each decision is ``{"item": <id>, ...}`` or ``{"group": {"kind": k, "group_key": g},
    ...}`` with ``choice`` (one of the item's choices) or ``choice: "reopen"``, plus
    ``value`` or ``option`` where the choice needs one. Group decisions apply first, so a
    per-row override in the same request wins.
    """
    if job.status != GenerationJob.Status.READY:
        raise ValidationError({"non_field": ["This build isn't ready for review."]})
    require_reviewable(job)
    ordered = sorted(decisions, key=lambda d: 0 if "group" in d else 1)
    now = timezone.now()
    changed = 0
    structure_ops: list[dict[str, Any]] = []
    with transaction.atomic():
        for decision in ordered:
            choice = decision.get("choice")
            if "group" in decision:
                group = decision["group"] or {}
                items = job.review_items.filter(
                    current=True, kind=group.get("kind"), group_key=group.get("group_key", "")
                )
            else:
                items = job.review_items.filter(current=True, pk=decision.get("item"))
            items = list(items)
            if not items:
                raise ValidationError({"decisions": ["One of these items no longer exists."]})
            for item in items:
                if choice == "reopen":
                    item.status, item.resolution = ReviewItem.Status.OPEN, None
                    item.resolved_by = item.resolved_at = None
                else:
                    if choice not in item.choices:
                        raise ValidationError(
                            {"decisions": [f"'{choice}' isn't an option for: {item.message}"]}
                        )
                    resolution = {"choice": choice}
                    if choice == "value":
                        value = str(decision.get("value", "")).strip()
                        if not value:
                            raise ValidationError({"decisions": ["Type the correct value."]})
                        resolution["value"] = value[:500]
                    if choice == "use_option":
                        resolution["option"] = str(decision.get("option", ""))
                    if choice == "undo" and item.kind == "type_choice" and item.field_id:
                        structure_ops.append(
                            {"op": "change_type", "field_id": item.field_id, "type": "text"}
                        )
                    item.status = ReviewItem.Status.RESOLVED
                    item.resolution = resolution
                    item.resolved_by = user
                    item.resolved_at = now
                item.save(update_fields=["status", "resolution", "resolved_by", "resolved_at"])
                changed += 1
        if structure_ops:
            _apply_structure(job, structure_ops)
        refresh_mapping(job)
    return changed


# --- Structure edits ------------------------------------------------------------------------

EDITABLE_TYPES = {"text", "integer", "decimal", "money", "boolean", "date", "enum"}


def edit_structure(job: GenerationJob, user, operations: list[dict[str, Any]]) -> None:
    """Owner edits on the review screen; every one is re-validated by the backend."""
    if job.status != GenerationJob.Status.READY or job.draft_id is None:
        raise ValidationError({"non_field": ["This build isn't ready for review."]})
    require_reviewable(job)
    with transaction.atomic():
        _apply_structure(job, operations)
        refresh_mapping(job)


def _apply_structure(job: GenerationJob, operations: list[dict[str, Any]]) -> None:
    document = registry.to_document(job.draft)
    for k in registry.ENVELOPE_KEYS:
        if k != "spec_version":
            document.pop(k, None)
    tables = {t["id"]: t for t in document["tables"]}
    fields = {f["id"]: (t, f) for t in document["tables"] for f in t["fields"]}
    currency = job.workspace.currency

    for op in operations:
        kind = op.get("op")
        if kind == "rename_table":
            table = tables.get(op.get("table_id"))
            if table is None:
                raise ValidationError({"operations": ["That table doesn't exist."]})
            table["label"] = str(op.get("label", "")).strip()[:120]
        elif kind in ("rename_field", "change_type", "set_required", "set_options"):
            found = fields.get(op.get("field_id"))
            if found is None:
                raise ValidationError({"operations": ["That field doesn't exist."]})
            _table, f = found
            if kind == "rename_field":
                f["label"] = str(op.get("label", "")).strip()[:120]
            elif kind == "set_required":
                f["required"] = bool(op.get("required"))
                for rel in document["relationships"]:
                    if rel["from_field"] == f["id"]:
                        rel["optional"] = not f["required"]
                        if f["required"] and rel.get("on_delete") == "set_null":
                            rel["on_delete"] = "restrict"
            elif kind == "set_options":
                if f["type"] != "enum":
                    raise ValidationError({"operations": ["Only a list of choices has options."]})
                f["options"] = _options(op.get("options") or [], f.get("options") or [])
            else:
                _change_type(f, str(op.get("type")), currency)
                for m in document.get("source_mappings", []):
                    if m["field"] == f["id"]:
                        m["transform"] = _TRANSFORM_FOR.get(op.get("type"), "trim")
        elif kind == "reject_link":
            rel = next(
                (r for r in document["relationships"] if r["id"] == op.get("relationship_id")),
                None,
            )
            if rel is None:
                raise ValidationError({"operations": ["That link doesn't exist."]})
            document["relationships"].remove(rel)
            _table, f = fields[rel["from_field"]]
            f["type"] = "text"
            for m in document.get("source_mappings", []):
                if m["field"] == f["id"]:
                    m["transform"] = "trim"
        else:
            raise ValidationError({"operations": [f"Unknown change '{kind}'."]})
    try:
        job.draft = registry.update_draft(job.draft, document)
    except SSDValidationError as exc:
        raise ValidationError({"operations": [e["message"] for e in exc.errors[:5]]}) from exc
    except registry.RegistryError as exc:
        raise ValidationError({"operations": [str(exc)]}) from exc
    job.draft.refresh_from_db()


_TRANSFORM_FOR = {
    "text": "trim",
    "integer": "parse_integer",
    "decimal": "parse_decimal",
    "money": "parse_money",
    "boolean": "parse_boolean",
    "date": "parse_date_day_first",
    "enum": "enum_lookup",
}


def _options(labels: list[Any], current: list[dict[str, str]]) -> list[dict[str, str]]:
    by_label = {o["label"].casefold(): o for o in current}
    taken: set[str] = set()
    options = []
    for raw in labels[:100]:
        label = str(raw).strip()[:120]
        if not label:
            continue
        existing = by_label.get(label.casefold())
        key = existing["key"] if existing and existing["key"] not in taken else None
        key = key or make_machine_key(label, taken)
        taken.add(key)
        options.append({"key": key, "label": label})
    if not options:
        raise ValidationError({"operations": ["A list of choices needs at least one option."]})
    return options


def _change_type(f: dict[str, Any], new_type: str, currency: str) -> None:
    if new_type not in EDITABLE_TYPES:
        raise ValidationError({"operations": [f"'{new_type}' isn't a type you can choose."]})
    if f["type"] == LogicalType.REFERENCE:
        raise ValidationError({"operations": ["Remove the link first to change this field."]})
    for k in ("max_length", "min_value", "max_value", "precision", "scale", "currency", "options"):
        f.pop(k, None)
    role = f.pop("display_role", None)
    if new_type == "money":
        f.update(type="decimal", scale=2, precision=18, currency=currency, display_role="money")
        return
    if new_type == "decimal":
        f.update(type="decimal", scale=4, precision=18)
    elif new_type == "enum":
        f.update(type="enum", options=[{"key": "other", "label": "Other"}])
    else:
        f["type"] = new_type
    keep = {
        "title": new_type == "text",
        "quantity": new_type in ("integer", "decimal"),
        "date": new_type == "date",
        "status": new_type == "enum",
    }
    if role and keep.get(role):
        f["display_role"] = role
