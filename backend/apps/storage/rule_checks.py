"""Checking AI-reasoned rules on a business's first records (ADR-32).

A workspace built from a description alone (or a file with nothing in a worked-out column)
has rules that are the AI's reasoning only. On the first records added:

* a filled-in value (copied or chosen when the record is saved) is compared with what the
  person kept: if they all keep it, the rule is checked; if anyone types something else,
  owners and admins are told, with an example, and asked to look at the rule;
* a live value (worked out from the record, never typed) can't be contradicted by typing, so
  once the first records are in, owners and admins are asked to look and confirm it.

Nothing here knows any business words.
"""

from typing import Any

from django.db.models import F

from .models import RuleCheck

FIRST_RECORDS = 5


def observe(workspace, table, data: dict[str, Any], filled) -> None:
    """Count one new record against each AI-reasoned rule of its table."""
    fields = [f for f in table.fields if f.rule is not None and f.rule.origin == "ai"]
    if not fields:
        return
    changed = {c.field.id: c for c in filled.changes}
    for f in fields:
        check, _ = RuleCheck.objects.get_or_create(
            workspace=workspace, field_id=f.id, defaults={"table_id": table.id}
        )
        if check.status != RuleCheck.Status.CHECKING:
            continue
        if f.rule.kind == "fill" and data.get(f.id) is None:
            continue  # nothing kept or typed to compare
        if f.id in changed:
            c = changed[f.id]
            example = {"worked_out": str(c.worked_out), "entered": str(c.entered)}
            examples = [*check.examples, example]
            RuleCheck.objects.filter(pk=check.pk).update(
                differed=F("differed") + 1, examples=examples[:3]
            )
        else:
            RuleCheck.objects.filter(pk=check.pk).update(agreed=F("agreed") + 1)
        check.refresh_from_db()
        if check.agreed + check.differed >= FIRST_RECORDS:
            _settle(workspace, table, f, check)


def _settle(workspace, table, field, check: RuleCheck) -> None:
    from apps.notifications.models import Notification
    from apps.tenancy.models import Membership, Role

    link = f"/w/{workspace.slug}/tables/{table.key}/rules"
    if field.rule.kind == "fill" and not check.differed:
        check.status = RuleCheck.Status.CHECKED
        check.save(update_fields=["status", "updated_at"])
        return
    if field.rule.kind == "fill":
        check.status = RuleCheck.Status.DIFFERED
        example = check.examples[0]
        title = f"Check how {field.label} is worked out"
        body = (
            f"On {check.differed} of your first {FIRST_RECORDS} {table.label.lower()}, "
            f"{field.label} was changed by hand (worked out as {example['worked_out']}, "
            f"entered {example['entered']}). If the rule is wrong, change it or type it in."
        )
    else:
        check.status = RuleCheck.Status.ASKED
        title = f"Is {field.label} worked out right?"
        body = (
            f"Your first {FIRST_RECORDS} {table.label.lower()} are in. {field.label} is "
            "worked out by the AI's reasoning, with nothing to check it against. Look at "
            "those records and confirm the rule, or change it."
        )
    check.save(update_fields=["status", "updated_at"])
    managers = Membership.objects.filter(
        workspace=workspace, role__in=[Role.OWNER, Role.ADMIN]
    ).values_list("user_id", flat=True)
    Notification.objects.bulk_create(
        [
            Notification(
                user_id=user_id,
                workspace=workspace,
                kind="rule_check",
                title=title[:200],
                body=body[:500],
                link=link,
            )
            for user_id in managers
        ]
    )


def status_for(workspace, field_ids: list[str]) -> dict[str, dict[str, Any]]:
    return {
        c.field_id: {"status": c.status, "agreed": c.agreed, "differed": c.differed}
        for c in RuleCheck.objects.filter(workspace=workspace, field_id__in=field_ids)
    }
