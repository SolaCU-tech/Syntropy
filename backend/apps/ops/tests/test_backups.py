"""Backups are made, pruned and proven to restore (Phase 5 step 7)."""

from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.utils import timezone

from apps.ops import backups
from apps.storage.testing import CUSTOMERS, customer_values

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def storage(tmp_path, monkeypatch):
    local = FileSystemStorage(location=tmp_path)
    monkeypatch.setattr(backups, "backup_storage", lambda: local)
    return local


def test_backup_and_restore_check_with_records(storage, store, owner):
    for i in range(3):
        store.create(CUSTOMERS, customer_values(i), actor=owner)
    made = backups.make_backup()
    assert made.counts["business_records"] == 3
    assert storage.exists(made.name) and storage.exists(made.name.replace(".dump", ".json"))

    check = backups.restore_check()
    assert check.name == made.name
    assert check.passed, check.restored
    assert check.restored["business_records"] == 3


def test_a_mismatch_fails_the_check():
    check = backups.RestoreCheck("x", {"business_records": 3}, {"business_records": 2})
    assert not check.passed
    assert not backups.RestoreCheck("x", {}, {}).passed


def test_old_backups_are_pruned_but_the_newest_is_kept(storage, settings):
    settings.BACKUP_KEEP_DAYS = 14
    old = (timezone.now() - timedelta(days=30)).strftime("%Y%m%d-%H%M%S")
    older = (timezone.now() - timedelta(days=40)).strftime("%Y%m%d-%H%M%S")
    for stamp in (older, old):
        storage.save(f"backups/syntropy-{stamp}.dump", ContentFile(b"x"))
        storage.save(f"backups/syntropy-{stamp}.json", ContentFile(b"{}"))
    assert backups.prune(storage) == [f"backups/syntropy-{older}.dump"]
    assert storage.exists(f"backups/syntropy-{old}.dump")


def test_no_backups_yet(storage):
    with pytest.raises(backups.BackupError, match="no backups"):
        backups.restore_check()


def test_pg_tool_prefers_pg_bin_dir(settings):
    from apps.ops.backups import pg_tool

    settings.PG_BIN_DIR = "/opt/pg16/bin"
    assert pg_tool("pg_dump") == "/opt/pg16/bin/pg_dump"


@pytest.mark.django_db
def test_pg_tool_matches_server_version(settings, monkeypatch):
    from apps.ops import backups

    settings.PG_BIN_DIR = ""
    monkeypatch.setattr(backups.Path, "exists", lambda self: True)
    from django.db import connection

    major = connection.cursor().connection.info.server_version // 10000
    assert backups.pg_tool("pg_restore") == f"/usr/lib/postgresql/{major}/bin/pg_restore"
