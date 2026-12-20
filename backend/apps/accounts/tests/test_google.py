"""Google sign-in through allauth's headless API (spec section 16): off until configured."""

from urllib.parse import parse_qs, urlparse

import pytest
from django.test import Client

pytestmark = pytest.mark.django_db

CONFIG = "/api/allauth/browser/v1/config"
REDIRECT = "/api/allauth/browser/v1/auth/provider/redirect"


@pytest.fixture
def google(settings):
    providers = {**settings.SOCIALACCOUNT_PROVIDERS}
    providers["google"] = {
        **providers["google"],
        "APPS": [{"client_id": "test-client.apps.googleusercontent.com", "secret": "x"}],
    }
    settings.SOCIALACCOUNT_PROVIDERS = providers


def providers(client):
    return client.get(CONFIG).json()["data"]["socialaccount"]["providers"]


def test_google_is_hidden_until_a_client_is_configured():
    assert providers(Client()) == []


def test_continue_with_google_redirects_to_google(google):
    client = Client()
    assert [p["id"] for p in providers(client)] == ["google"]
    response = client.post(
        REDIRECT,
        {
            "provider": "google",
            "process": "login",
            "callback_url": "http://localhost:5173/account/provider/callback",
        },
    )
    assert response.status_code == 302
    target = urlparse(response["Location"])
    assert target.netloc == "accounts.google.com"
    query = parse_qs(target.query)
    assert query["client_id"] == ["test-client.apps.googleusercontent.com"]
    assert query["redirect_uri"][0].endswith("/api/accounts/google/login/callback/")
    assert "email" in query["scope"][0]
