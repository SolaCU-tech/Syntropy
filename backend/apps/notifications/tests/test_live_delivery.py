"""Delivery through real mail servers. Skipped unless their settings are in the environment:

* ``MAILPIT_URL`` (and Mailpit's SMTP on ``EMAIL_HOST``/``EMAIL_PORT``): CI runs this one;
* ``RESEND_API_KEY`` and ``LIVE_EMAIL_TO``: run by hand, sends one real email via Resend.
"""

import json
import os
import time
import urllib.request
import uuid

import pytest
from django.test import override_settings

from apps.notifications.email import render
from apps.notifications.models import EmailLog
from apps.notifications.tasks import deliver_email

pytestmark = pytest.mark.django_db


def _send(to: str) -> EmailLog:
    rendered = render(
        "verify_email",
        {"verify_url": "http://localhost:5173/account/verify-email/x", "expiry_days": 3},
    )
    log = EmailLog.objects.create(template="verify_email", to=to, subject=rendered.subject)
    deliver_email.apply(args=(log.pk, rendered.subject, rendered.text, rendered.html))
    log.refresh_from_db()
    return log


@pytest.mark.skipif(not os.environ.get("MAILPIT_URL"), reason="MAILPIT_URL not set")
def test_verification_email_arrives_in_mailpit():
    to = f"check-{uuid.uuid4().hex[:8]}@example.com"
    with override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST=os.environ.get("EMAIL_HOST", "localhost"),
        EMAIL_PORT=int(os.environ.get("EMAIL_PORT", "1025")),
    ):
        log = _send(to)
    assert log.status == "sent", log.error
    base = os.environ["MAILPIT_URL"].rstrip("/")
    for _ in range(20):
        with urllib.request.urlopen(f"{base}/api/v1/search?query=to:{to}") as response:  # noqa: S310
            found = json.load(response)["messages"]
        if found:
            assert found[0]["Subject"] == "Confirm your email for Syntropy"
            return
        time.sleep(0.5)
    pytest.fail(f"No email to {to} in Mailpit")


@pytest.mark.skipif(
    not (os.environ.get("RESEND_API_KEY") and os.environ.get("LIVE_EMAIL_TO")),
    reason="RESEND_API_KEY and LIVE_EMAIL_TO not set",
)
def test_verification_email_goes_out_through_resend():
    with override_settings(
        EMAIL_BACKEND="anymail.backends.resend.EmailBackend",
        ANYMAIL={"RESEND_API_KEY": os.environ["RESEND_API_KEY"]},
    ):
        log = _send(os.environ["LIVE_EMAIL_TO"])
    assert log.status == "sent", log.error
    assert log.provider_message_id  # Resend accepted it and gave it an ID
