"""Database backups and the restore check (Phase 5 step 7; spec section 20).

``make_backup`` runs ``pg_dump`` (custom format) and stores the file, with the row counts of
the main tables, in the backups storage: S3 (or MinIO) under ``backups/``, or a local folder
when ``UPLOAD_STORAGE=local``. Dumps older than ``BACKUP_KEEP_DAYS`` are removed.

``restore_check`` proves a backup can be used: it restores the newest dump into a scratch
database on the same server, counts the same tables and compares them with the counts saved
at backup time, then drops the scratch database. The host's own backups (if any) are on top
of these, not instead of them.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.files.base import ContentFile, File
from django.core.files.storage import FileSystemStorage, Storage
from django.db import connection
from django.utils import timezone

logger = logging.getLogger("syntropy.ops")

PREFIX = "backups/"
SCRATCH_DB = "syntropy_restore_check"
# The tables a restore is checked against: accounts, workspaces, structure and records.
COUNTED = [
    "accounts_user",
    "tenancy_workspace",
    "tenancy_membership",
    "schema_registry_schemaversion",
    "business_records",
    "record_relationships",
    "audit_events",
]


class BackupError(RuntimeError):
    pass


def backup_storage() -> Storage:
    if settings.UPLOAD_STORAGE == "s3":
        from storages.backends.s3 import S3Storage

        options = dict(settings.STORAGES["uploads"]["OPTIONS"])
        options["bucket_name"] = settings.BACKUP_BUCKET or options["bucket_name"]
        options["file_overwrite"] = True
        return S3Storage(**options)
    return FileSystemStorage(location=settings.BASE_DIR / "uploads")


def _pg_env(database: str | None = None) -> tuple[dict[str, str], str]:
    db = settings.DATABASES["default"]
    env = {
        **os.environ,
        "PGHOST": str(db.get("HOST") or "localhost"),
        "PGPORT": str(db.get("PORT") or 5432),
        "PGUSER": str(db.get("USER") or ""),
        "PGPASSWORD": str(db.get("PASSWORD") or ""),
    }
    sslmode = (db.get("OPTIONS") or {}).get("sslmode")
    if sslmode:
        env["PGSSLMODE"] = sslmode
    return env, database or db["NAME"]


def pg_tool(name: str) -> str:
    """The pg_dump/pg_restore to run: ``PG_BIN_DIR`` if set, else the client matching the
    server's major version when one is installed (Debian/Ubuntu keep each version in
    /usr/lib/postgresql/<major>/bin), else whatever is on PATH. A newer client writes dumps
    with settings an older server rejects on restore (e.g. transaction_timeout from 17)."""
    if settings.PG_BIN_DIR:
        return str(Path(settings.PG_BIN_DIR) / name)
    major = connection.cursor().connection.info.server_version // 10000
    candidate = Path(f"/usr/lib/postgresql/{major}/bin/{name}")
    return str(candidate) if candidate.exists() else name


def _run(args: list[str], env: dict[str, str]) -> None:
    result = subprocess.run(args, env=env, capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        raise BackupError(f"{args[0]} failed: {result.stderr.strip()[-500:]}")


def table_counts(cursor) -> dict[str, int]:
    counts = {}
    for table in COUNTED:
        cursor.execute("SELECT to_regclass(%s) IS NOT NULL", [table])
        if not cursor.fetchone()[0]:
            continue
        cursor.execute(f'SELECT count(*) FROM "{table}"')  # noqa: S608 - fixed table names
        counts[table] = cursor.fetchone()[0]
    return counts


@dataclass
class Backup:
    name: str
    size: int
    counts: dict[str, int]
    removed: list[str] = field(default_factory=list)


def make_backup() -> Backup:
    env, database = _pg_env()
    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    name = f"{PREFIX}syntropy-{stamp}.dump"
    with connection.cursor() as cursor:
        counts = table_counts(cursor)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "db.dump"
        _run(
            [
                pg_tool("pg_dump"),
                "--format=custom",
                "--no-owner",
                "--no-acl",
                f"--file={path}",
                database,
            ],
            env,
        )
        storage = backup_storage()
        with path.open("rb") as handle:
            storage.save(name, File(handle))
        size = path.stat().st_size
    meta = {"name": name, "created_at": timezone.now().isoformat(), "size": size, "counts": counts}
    storage.save(name.replace(".dump", ".json"), ContentFile(json.dumps(meta, indent=2).encode()))
    removed = prune(storage)
    logger.info("Backup made", extra={"backup": name, "bytes": size, "removed": len(removed)})
    return Backup(name, size, counts, removed)


def _dumps(storage: Storage) -> list[str]:
    try:
        _, files = storage.listdir(PREFIX.rstrip("/"))
    except FileNotFoundError:
        return []
    return sorted(
        f"{PREFIX}{f}" for f in files if f.startswith("syntropy-") and f.endswith(".dump")
    )


def prune(storage: Storage) -> list[str]:
    cutoff = (timezone.now() - timedelta(days=settings.BACKUP_KEEP_DAYS)).strftime("%Y%m%d-%H%M%S")
    dumps = _dumps(storage)
    removed = []
    # Always keep the newest, however old it is.
    for name in dumps[:-1]:
        if name[len(PREFIX) + len("syntropy-") :].removesuffix(".dump") < cutoff:
            storage.delete(name)
            if storage.exists(name.replace(".dump", ".json")):
                storage.delete(name.replace(".dump", ".json"))
            removed.append(name)
    return removed


@dataclass
class RestoreCheck:
    name: str
    expected: dict[str, int]
    restored: dict[str, int]

    @property
    def passed(self) -> bool:
        return bool(self.expected) and all(
            self.restored.get(table) == count for table, count in self.expected.items()
        )


def restore_check(name: str | None = None) -> RestoreCheck:
    import psycopg

    storage = backup_storage()
    dumps = _dumps(storage)
    if name is None:
        if not dumps:
            raise BackupError("There are no backups yet. Run `manage.py backup_db` first.")
        name = dumps[-1]
    with storage.open(name.replace(".dump", ".json")) as handle:
        expected: dict[str, Any] = json.load(handle)["counts"]
    env, live = _pg_env()
    admin = psycopg.connect(
        host=env["PGHOST"],
        port=env["PGPORT"],
        user=env["PGUSER"],
        password=env["PGPASSWORD"],
        dbname=live,
        autocommit=True,
        **({"sslmode": env["PGSSLMODE"]} if "PGSSLMODE" in env else {}),
    )
    try:
        admin.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"')
        admin.execute(f'CREATE DATABASE "{SCRATCH_DB}"')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db.dump"
            with storage.open(name) as source, path.open("wb") as target:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    target.write(chunk)
            _run(
                [
                    pg_tool("pg_restore"),
                    "--no-owner",
                    "--no-acl",
                    f"--dbname={SCRATCH_DB}",
                    str(path),
                ],
                env,
            )
        with (
            psycopg.connect(
                host=env["PGHOST"],
                port=env["PGPORT"],
                user=env["PGUSER"],
                password=env["PGPASSWORD"],
                dbname=SCRATCH_DB,
            ) as scratch,
            scratch.cursor() as cursor,
        ):
            restored = table_counts(cursor)
    finally:
        admin.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
        admin.close()
    check = RestoreCheck(name, expected, restored)
    logger.info("Restore check", extra={"backup": name, "passed": check.passed})
    return check
