"""Sign-up with email verification and password reset through django-allauth headless
(Phase 3.5), sending Syntropy's own templates through the email queue."""

import re
from urllib.parse import unquote

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.notifications.models import EmailLog

BASE = "/api/allauth/browser/v1"
PASSWORD = "a-long-test-passphrase-42"  # noqa: S105


@pytest.fixture
def api(db) -> APIClient:
    return APIClient()


def signup(api, django_capture_on_commit_callbacks, email="bisi@example.com"):
    with django_capture_on_commit_callbacks(execute=True):
        return api.post(
            f"{BASE}/auth/signup",
            {"email": email, "password": PASSWORD, "first_name": "Bisi"},
            format="json",
        )


def verify_key(message) -> str:
    match = re.search(r"/account/verify-email/(\S+)", message.body)
    assert match, message.body
    return unquote(match.group(1))  # the frontend route decodes it the same way


def test_sign_up_sends_a_verification_email_with_a_frontend_link(
    api, django_capture_on_commit_callbacks
):
    response = signup(api, django_capture_on_commit_callbacks)
    # 401 with a pending "verify_email" flow: signed up, not signed in yet.
    assert response.status_code == 401
    assert any(f["id"] == "verify_email" for f in response.json()["data"]["flows"])

    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["bisi@example.com"]
    assert message.subject == "Confirm your email for Syntropy"
    assert "Hello Bisi" in message.body
    assert "http://localhost:5173/account/verify-email/" in message.body
    assert "&amp;" not in message.body  # plain text isn't HTML-escaped
    html = message.alternatives[0][0]
    assert "Confirm my email" in html

    log = EmailLog.objects.get()
    assert (log.template, log.status, log.attempts) == ("verify_email", "sent", 1)
    assert log.user.first_name == "Bisi"


def test_sign_in_waits_for_verification_then_works(api, django_capture_on_commit_callbacks):
    signup(api, django_capture_on_commit_callbacks)
    key = verify_key(mail.outbox[0])

    fresh = APIClient(enforce_csrf_checks=False)
    refused = fresh.post(
        "/api/auth/login/", {"username": "bisi@example.com", "password": PASSWORD}, format="json"
    )
    assert refused.status_code == 400
    assert refused.json()["code"] == "email_unverified"

    verified = api.post(f"{BASE}/auth/email/verify", {"key": key}, format="json")
    assert verified.status_code == 200, verified.json()

    # Signing in by email address works once verified.
    ok = fresh.post(
        "/api/auth/login/", {"username": "bisi@example.com", "password": PASSWORD}, format="json"
    )
    assert ok.status_code == 200, ok.json()
    assert ok.json()["user"]["first_name"] == "Bisi"


def test_password_reset_sends_our_template(api, django_capture_on_commit_callbacks):
    signup(api, django_capture_on_commit_callbacks)
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        response = APIClient().post(
            f"{BASE}/auth/password/request", {"email": "bisi@example.com"}, format="json"
        )
    assert response.status_code == 200
    assert len(mail.outbox) == 1
    assert mail.outbox[0].subject == "Reset your Syntropy password"
    assert "http://localhost:5173/account/reset-password/" in mail.outbox[0].body


def test_password_reset_for_an_unknown_address_sends_nothing(
    api, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post(
            f"{BASE}/auth/password/request", {"email": "nobody@example.com"}, format="json"
        )
    assert response.status_code == 200  # same answer, so addresses can't be probed
    assert mail.outbox == []


def test_existing_accounts_without_an_email_record_still_sign_in(make_user):
    make_user("demo")
    client = APIClient()
    response = client.post(
        "/api/auth/login/", {"username": "demo", "password": "pw"}, format="json"
    )
    assert response.status_code == 200
