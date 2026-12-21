"""The one sending interface for transactional email (Phase 3.5, Email).

Callers name a template and give a context; this renders the subject, plain-text and HTML
bodies from ``templates/email/<template>/``, records an ``EmailLog`` row and queues a Celery
job that sends it with retries. Which provider sends it (Mailpit locally, Resend in
production) is a setting (``EMAIL_PROVIDER``), so callers never change.
"""

import logging
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string

from .models import EmailLog

logger = logging.getLogger("syntropy.email")

TEMPLATES = {
    "verify_email",
    "password_reset",
    "member_invite",
    "workspace_ready",
    "weekly_digest",
    "report_email",
}


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    text: str
    html: str


def render(template: str, context: dict[str, Any]) -> RenderedEmail:
    if template not in TEMPLATES:
        raise ValueError(f"Unknown email template '{template}'")
    ctx = {"frontend_url": settings.FRONTEND_URL, **context}
    subject = render_to_string(f"email/{template}/subject.txt", ctx)
    return RenderedEmail(
        subject=" ".join(subject.split())[:200],
        text=render_to_string(f"email/{template}/body.txt", ctx),
        html=render_to_string(f"email/{template}/body.html", ctx),
    )


def send_email(
    template: str,
    to: str,
    context: dict[str, Any],
    *,
    workspace=None,
    user=None,
) -> EmailLog:
    """Render and queue an email. It's sent after the surrounding transaction commits, so a
    rolled-back sign-up never sends a verification email."""
    rendered = render(template, context)
    return send_rendered(template, to, rendered, workspace=workspace, user=user)


def send_rendered(
    template: str,
    to: str,
    rendered: RenderedEmail,
    *,
    workspace=None,
    user=None,
    attachments: list[tuple[str, str, str]] | None = None,
) -> EmailLog:
    from .tasks import MAX_RETRIES, deliver_email

    log = EmailLog.objects.create(
        template=template,
        to=to,
        subject=rendered.subject,
        provider=settings.EMAIL_PROVIDER,
        workspace=workspace,
        user=user if user is not None and getattr(user, "pk", None) else None,
    )
    logger.info("Email queued", extra={"email_id": log.pk, "template": template})
    args: tuple = (log.pk, rendered.subject, rendered.text, rendered.html)
    if attachments:
        args = (*args, [list(a) for a in attachments])

    def enqueue() -> None:
        try:
            deliver_email.delay(*args)
        except Exception:
            # The queue (Redis) is down. Don't lose a verification or reset email over it:
            # log the problem and send it now, in this request, with no retries.
            logger.exception("Couldn't queue an email; sending it right away instead")
            deliver_email.apply(args=args, retries=MAX_RETRIES)

    transaction.on_commit(enqueue)
    return log


# The emails the product sends. Each is a thin wrapper so callers can't get the context wrong.


def send_member_invite(*, to: str, workspace, invited_by, accept_url: str) -> EmailLog:
    """Phase 5 builds invitations; the template and sending path are ready for it."""
    return send_email(
        "member_invite",
        to,
        {
            "workspace_name": workspace.name,
            "inviter_name": invited_by.get_full_name() or invited_by.get_username(),
            "accept_url": accept_url,
        },
        workspace=workspace,
    )


def send_workspace_ready(*, user, workspace, workspace_url: str) -> EmailLog:
    """Sent when AI generation finishes and the workspace is ready for review (Phase 4)."""
    return send_email(
        "workspace_ready",
        user.email,
        {
            "first_name": user.first_name,
            "workspace_name": workspace.name,
            "workspace_url": workspace_url,
        },
        workspace=workspace,
        user=user,
    )
