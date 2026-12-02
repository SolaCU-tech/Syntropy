from io import StringIO
from unittest import mock

import pytest
from django.core import mail
from django.core.management import CommandError, call_command

from apps.ops.tasks import heartbeat

pytestmark = pytest.mark.django_db


def test_email_check_sends_a_verification_email_now():
    out = StringIO()
    call_command("ops_check", "email", "me@example.com", stdout=out)
    assert mail.outbox[0].to == ["me@example.com"]
    assert mail.outbox[0].subject == "Confirm your email for Syntropy"
    assert "Sent via locmem" in out.getvalue()


def test_jobs_check_sees_a_new_heartbeat():
    with mock.patch(
        "apps.ops.management.commands.ops_check.time.sleep",
        side_effect=lambda _seconds: heartbeat(),
    ):
        call_command("ops_check", "jobs", "--wait", "5", stdout=StringIO())


def test_jobs_check_fails_without_a_heartbeat():
    with (
        mock.patch("apps.ops.management.commands.ops_check.time.sleep"),
        pytest.raises(CommandError, match="No heartbeat"),
    ):
        call_command("ops_check", "jobs", "--wait", "0", stdout=StringIO())


def test_error_check_tags_the_workspace(settings, workspace):
    settings.SENTRY_DSN = "https://key@example.invalid/1"
    with (
        mock.patch("apps.ops.monitoring.capture_exception", return_value="evt1") as capture,
        mock.patch("apps.ops.monitoring.flush"),
        mock.patch("apps.ops.management.commands.ops_check.bind_workspace") as bind,
    ):
        out = StringIO()
        call_command("ops_check", "error", "--workspace", workspace.slug, stdout=out)
    bind.assert_called_once_with(workspace.id)
    assert type(capture.call_args.args[0]).__name__ == "DeliberateTestError"
    assert "evt1" in out.getvalue()


def test_error_check_needs_sentry(settings, workspace):
    settings.SENTRY_DSN = ""
    with pytest.raises(CommandError, match="SENTRY_DSN"):
        call_command("ops_check", "error", "--workspace", workspace.slug)
