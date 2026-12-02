"""The sending interface: templates, queueing after commit, retries, delivery logs and
bounce reports."""

from unittest import mock

import pytest
from anymail.signals import AnymailTrackingEvent, tracking
from django.core import mail

from apps.notifications import email as emails
from apps.notifications.models import EmailLog
from apps.notifications.tasks import MAX_RETRIES, deliver_email

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("template", "context", "expect"),
    [
        ("verify_email", {"verify_url": "https://x.test/v?a=1&b=2", "expiry_days": 3}, "Confirm"),
        ("password_reset", {"reset_url": "https://x.test/r?a=1&b=2"}, "Reset"),
        (
            "member_invite",
            {
                "workspace_name": "Ade & Sons",
                "inviter_name": "Ade",
                "accept_url": "https://x.test/i",
            },
            "invited you",
        ),
        (
            "workspace_ready",
            {"workspace_name": "Ade & Sons", "workspace_url": "https://x.test/w"},
            "ready",
        ),
    ],
)
def test_every_template_renders(template, context, expect):
    rendered = emails.render(template, context)
    assert expect in rendered.subject
    assert "&amp;" not in rendered.text and "&amp;" not in rendered.subject
    assert "<html" in rendered.html
    for value in context.values():
        assert str(value) in rendered.text


def test_unknown_templates_are_refused():
    with pytest.raises(ValueError):
        emails.render("nope", {})


def test_email_is_sent_only_after_the_transaction_commits(
    owner, workspace, django_capture_on_commit_callbacks
):
    owner.email = "owner@example.com"
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        log = emails.send_workspace_ready(
            user=owner, workspace=workspace, workspace_url="http://x.test/w"
        )
    assert mail.outbox == []
    assert log.status == "queued"
    for callback in callbacks:
        callback()
    assert len(mail.outbox) == 1
    assert mail.outbox[0].subject == "Your workspace Ade's Provisions is ready"
    log.refresh_from_db()
    assert (log.status, log.workspace_id, log.user_id) == ("sent", workspace.id, owner.id)


def test_member_invite(owner, workspace, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        emails.send_member_invite(
            to="new@example.com", workspace=workspace, invited_by=owner, accept_url="http://x/i"
        )
    assert mail.outbox[0].to == ["new@example.com"]
    assert "owner invited you to Ade's Provisions" in mail.outbox[0].subject


def _queued_log() -> EmailLog:
    return EmailLog.objects.create(template="verify_email", to="a@example.com", subject="Hi")


def test_a_failed_send_retries_then_marks_the_email_failed():
    log = _queued_log()
    with mock.patch(
        "django.core.mail.EmailMultiAlternatives.send", side_effect=ConnectionError("down")
    ):
        # Eager mode runs the retries inline, up to MAX_RETRIES.
        result = deliver_email.apply(args=(log.pk, "Hi", "body", "<p>body</p>"))
    assert isinstance(result.result, ConnectionError)
    log.refresh_from_db()
    assert log.status == "failed"
    assert log.attempts == MAX_RETRIES + 1
    assert "ConnectionError: down" in log.error


def test_a_redelivered_job_doesnt_send_twice():
    log = _queued_log()
    deliver_email.apply(args=(log.pk, "Hi", "body", ""))
    deliver_email.apply(args=(log.pk, "Hi", "body", ""))
    assert len(mail.outbox) == 1
    assert mail.outbox[0].alternatives == []


def test_bounce_reports_update_the_log():
    log = _queued_log()
    log.provider_message_id = "re_123"
    log.status = "sent"
    log.save()
    event = AnymailTrackingEvent(event_type="bounced", message_id="re_123", recipient=log.to)
    tracking.send(sender=object, event=event, esp_name="Resend")
    log.refresh_from_db()
    assert log.status == "bounced"


def test_email_is_sent_right_away_when_the_queue_is_down(
    owner, workspace, django_capture_on_commit_callbacks
):
    owner.email = "owner@example.com"
    with (
        mock.patch.object(deliver_email, "delay", side_effect=ConnectionRefusedError("redis")),
        django_capture_on_commit_callbacks(execute=True),
    ):
        log = emails.send_workspace_ready(user=owner, workspace=workspace, workspace_url="http://x")
    assert len(mail.outbox) == 1
    log.refresh_from_db()
    assert log.status == "sent"
