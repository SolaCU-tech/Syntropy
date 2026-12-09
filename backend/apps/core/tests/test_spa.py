"""Production serves the React app's routes from FRONTEND_DIST (Phase 5 step 7)."""

import pytest


@pytest.fixture
def dist(tmp_path, settings):
    (tmp_path / "index.html").write_text("<!doctype html><title>Syntropy</title>")
    settings.FRONTEND_DIST = str(tmp_path)
    return tmp_path


def test_app_routes_get_the_index_page_uncached(client, dist):
    for path in ("/login", "/w/ades/home", "/invite/abc"):
        response = client.get(path)
        assert response.status_code == 200
        assert b"<title>Syntropy</title>" in response.content
        assert "no-cache" in response["Cache-Control"]


def test_api_paths_are_never_the_app(client, dist):
    assert client.get("/api/nope/").status_code == 404
    assert b"Syntropy" not in client.get("/api/nope/").content


def test_without_a_build_there_is_no_app(client, settings):
    settings.FRONTEND_DIST = ""
    assert client.get("/login").status_code == 404
