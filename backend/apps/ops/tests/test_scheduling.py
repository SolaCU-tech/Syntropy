"""Scheduled jobs (Phase 3.5): stored schedules, the standard jobs, and per-workspace jobs
that revalidate their workspace."""

import logging
from datetime import timedelta
from unittest import mock

import pytest
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from apps.ops import context, schedules, tasks
from apps.ops.jobs import workspace_job
from apps.sync.tasks import watch_sync_batches
from apps.tenancy.models import Workspace

pytestmark = pytest.mark.django_db


def test_migrate_creates_the_standard_schedules():
    names = set(PeriodicTask.objects.values_list("name", flat=True))
    assert {s["name"] for s in schedules.STANDARD_SCHEDULES} <= names
    nightly = PeriodicTask.objects.get(name="Nightly insight refresh")
    assert (nightly.crontab.hour, nightly.crontab.minute) == ("1", "0")
    assert PeriodicTask.objects.get(name="Heartbeat (every minute)").interval.every == 60


def test_schedules_changed_in_admin_are_left_alone():
    task = PeriodicTask.objects.get(name="Nightly clean-up")
    task.enabled = False
    task.save()
    assert schedules.ensure_schedules() == []
    assert PeriodicTask.objects.get(name="Nightly clean-up").enabled is False


def test_every_scheduled_task_is_registered():
    from config.celery import app

    app.loader.import_default_modules()
    for spec in schedules.STANDARD_SCHEDULES:
        assert spec["task"] in app.tasks, spec["task"]


def test_heartbeat_records_when_it_ran(caplog):
    with caplog.at_level(logging.INFO, logger="syntropy.jobs"):
        result = tasks.heartbeat.apply().get()
    assert cache.get(tasks.HEARTBEAT_KEY) == result
    assert "Heartbeat" in caplog.text


def test_cleanup_removes_expired_sessions(caplog):
    Session.objects.create(
        session_key="old", session_data="", expire_date=timezone.now() - timedelta(days=1)
    )
    Session.objects.create(
        session_key="new", session_data="", expire_date=timezone.now() + timedelta(days=1)
    )
    with caplog.at_level(logging.INFO, logger="syntropy.jobs"):
        removed = tasks.cleanup.apply().get()
    assert removed["expired_sessions"] == 1
    assert list(Session.objects.values_list("session_key", flat=True)) == ["new"]
    assert "Clean-up finished" in caplog.text


def test_insight_refresh_fans_out_one_job_per_active_workspace(workspace, owner):
    from apps.tenancy.services import create_workspace

    workspace.status = Workspace.Status.ACTIVE
    workspace.save()
    archived = create_workspace(owner, "Old shop")
    archived.status = Workspace.Status.ARCHIVED
    archived.save()
    with mock.patch.object(tasks.refresh_workspace_insights, "delay") as delay:
        assert tasks.refresh_all_insights.apply().get() == 1
    delay.assert_called_once_with(str(workspace.id))


def test_workspace_jobs_revalidate_and_bind_their_workspace(workspace, caplog):
    seen = {}

    @workspace_job("tests.capture_workspace")
    def capture(ws):
        seen["workspace"] = ws
        seen["bound"] = context.workspace_id.get()
        return "ran"

    assert capture.apply(args=(str(workspace.id),)).get() == "ran"
    assert seen == {"workspace": workspace, "bound": str(workspace.id)}

    workspace.status = Workspace.Status.ARCHIVED
    workspace.save()
    seen.clear()
    with caplog.at_level(logging.INFO, logger="syntropy.jobs"):
        assert capture.apply(args=(str(workspace.id),)).get() == {"skipped": True}
        assert capture.apply(args=("not-a-uuid",)).get() == {"skipped": True}
    assert seen == {}
    assert "no longer exists or is archived" in caplog.text


def test_insight_refresh_slot_runs_for_a_workspace(workspace):
    result = tasks.refresh_workspace_insights.apply(args=(str(workspace.id),)).get()
    assert result == {"workspace_id": str(workspace.id), "insights": 0}


def test_sync_watch_summarises_recent_operations(caplog):
    with caplog.at_level(logging.INFO, logger="syntropy.jobs"):
        assert watch_sync_batches.apply().get() == {"total": 0, "problems": 0}
    assert "Sync activity" in caplog.text
