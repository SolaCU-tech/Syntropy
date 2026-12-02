"""Monitoring (Phase 3.5): JSON logs with context, request IDs, health checks, alerts for
repeatedly failing jobs, and error reports that carry IDs but no record values."""

import json
import logging
from unittest import mock

import pytest
from celery import shared_task
from django.core import mail
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.ops import alerts, context, monitoring, tasks
from apps.ops.logging import ContextFilter, JsonFormatter


def _format(record: logging.LogRecord) -> dict:
    ContextFilter().filter(record)
    return json.loads(JsonFormatter().format(record))


def test_json_logs_carry_the_context_ids_and_extras():
    with context.bound(request_id="req-1", workspace_id="ws-1", job_id=None):
        record = logging.makeLogRecord(
            {"name": "x", "levelname": "INFO", "msg": "Imported %s", "args": (3,), "rows": 3}
        )
        entry = _format(record)
    assert entry["message"] == "Imported 3"
    assert entry["level"] == "info"
    assert (entry["request_id"], entry["workspace_id"], entry["rows"]) == ("req-1", "ws-1", 3)
    assert "job_id" not in entry


@pytest.mark.django_db
def test_requests_get_an_id_and_workspace_requests_are_tagged(owner, workspace, caplog):
    client = APIClient()
    client.force_authenticate(owner)
    with caplog.at_level(logging.INFO, logger="syntropy.request"):
        response = client.get(f"/api/workspaces/{workspace.id}/?secret=1")
    assert len(response["X-Request-ID"]) == 32
    record = next(r for r in caplog.records if r.name == "syntropy.request")
    assert record.workspace_id == str(workspace.id)
    assert record.path == f"/api/workspaces/{workspace.id}/"  # no query string in logs
    assert record.status == 200

    kept = client.get("/api/health/", HTTP_X_REQUEST_ID="trace-abc-123")
    assert kept["X-Request-ID"] == "trace-abc-123"
    replaced = client.get("/api/health/", HTTP_X_REQUEST_ID="bad id with spaces")
    assert replaced["X-Request-ID"] != "bad id with spaces"


@pytest.mark.django_db
def test_readiness_reports_database_redis_and_workers():
    with mock.patch("apps.ops.health.check_redis", return_value="ok"):
        body = APIClient().get("/api/health/ready/").json()
        assert body == {
            "status": "degraded",
            "database": "ok",
            "redis": "ok",
            "workers": "unknown",
            "last_heartbeat_seconds_ago": None,
        }
        tasks.heartbeat.apply()
        body = APIClient().get("/api/health/ready/").json()
    assert body["status"] == "ok"
    assert body["workers"] == "ok"
    cache.set(tasks.HEARTBEAT_KEY, 0)
    assert APIClient().get("/api/health/ready/").json()["workers"] == "stale"


@pytest.mark.django_db
def test_readiness_is_503_when_the_database_is_down():
    with (
        mock.patch("apps.ops.health.check_database", return_value="unavailable"),
        mock.patch("apps.ops.health.check_redis", return_value="ok"),
    ):
        assert APIClient().get("/api/health/ready/").status_code == 503


def test_alert_fires_once_after_repeated_failures(settings, caplog):
    settings.OPS_ALERT_FAILURES = 3
    settings.OPS_ALERT_EMAILS = ["ops@example.com"]
    with (
        caplog.at_level(logging.ERROR, logger="syntropy.alerts"),
        mock.patch.object(alerts, "capture_message") as sentry,
    ):
        results = [alerts.record_failure("job.x", now=1000 + i) for i in range(5)]
    assert results == [False, False, True, False, False]
    sentry.assert_called_once()
    assert len(mail.outbox) == 1
    assert "job.x" in mail.outbox[0].subject
    assert "failed 3 times" in caplog.text


def test_failures_outside_the_window_dont_add_up(settings):
    settings.OPS_ALERT_FAILURES = 2
    settings.OPS_ALERT_WINDOW_SECONDS = 60
    assert alerts.record_failure("job.y", now=1000) is False
    assert alerts.record_failure("job.y", now=1100) is False


@shared_task(name="tests.always_fails")
def always_fails():
    raise RuntimeError("boom")


@pytest.mark.django_db
def test_failing_celery_jobs_are_counted(settings):
    settings.OPS_ALERT_FAILURES = 2
    with mock.patch.object(alerts, "_alert") as alert:
        for _ in range(2):
            always_fails.apply()
    alert.assert_called_once()
    assert alert.call_args.args[0] == "tests.always_fails"


def test_error_reports_never_carry_record_values():
    event = {
        "request": {
            "url": "http://x/api/workspaces/1/records/",
            "data": {"name": "Mama Bisi", "amount": "18400.00"},
            "cookies": {"sessionid": "s"},
            "query_string": "q=Mama",
            "headers": {"Cookie": "sessionid=s", "User-Agent": "UA", "X-CSRFToken": "t"},
        },
        "user": {"email": "a@b.c"},
        "extra": {"celery-job": {"task_name": "t", "args": ["Mama Bisi"], "kwargs": {"a": 1}}},
        "exception": {
            "values": [{"stacktrace": {"frames": [{"function": "f", "vars": {"v": "Mama"}}]}}]
        },
        "tags": {"workspace_id": "ws-1"},
    }
    scrubbed = monitoring._scrub(event)
    text = json.dumps(scrubbed)
    assert "Mama" not in text and "18400" not in text and "sessionid" not in text
    assert scrubbed["request"]["headers"] == {"User-Agent": "UA"}
    assert scrubbed["tags"] == {"workspace_id": "ws-1"}
    assert "user" not in scrubbed


def test_sentry_is_off_without_a_dsn(settings):
    settings.SENTRY_DSN = ""
    assert monitoring.init_sentry() is False
    assert monitoring.capture_message("x") is None


def test_celery_log_lines_dont_carry_job_arguments_or_results():
    record = logging.makeLogRecord(
        {
            "name": "celery.app.trace",
            "levelname": "INFO",
            "msg": "Task %(name)s[%(id)s] succeeded in %(runtime)ss: %(return_value)s",
            "args": {"name": "t", "id": "1", "runtime": 0.1, "return_value": "secret-link"},
            "data": {
                "name": "t",
                "id": "1",
                "runtime": 0.1,
                "args": "('Mama',)",
                "kwargs": "{}",
                "return_value": "secret-link",
            },
        }
    )
    entry = _format(record)
    assert "secret-link" not in json.dumps(entry) and "Mama" not in json.dumps(entry)
    assert entry["message"] == "Task t[1] succeeded in 0.1s"


def test_only_requests_and_jobs_are_traced(settings):
    settings.SENTRY_TRACES_SAMPLE_RATE = 0.5
    sample = monitoring._traces_sampler
    assert sample({"transaction_context": {"op": "http.server"}, "parent_sampled": None}) == 0.5
    assert sample({"transaction_context": {"op": "queue.process"}, "parent_sampled": None}) == 0.5
    # A management command's database queries are not traced on their own.
    assert sample({"transaction_context": {"op": "db"}, "parent_sampled": None}) == 0.0
    assert sample({"transaction_context": {"op": "db"}, "parent_sampled": True}) == 1.0
