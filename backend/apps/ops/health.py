"""Health checks for web, workers, Redis and PostgreSQL (Phase 3.5, Monitoring)."""

import time

from django.conf import settings
from django.core.cache import cache
from django.db import connection

from .tasks import HEARTBEAT_KEY

# The heartbeat job runs every minute; three missed beats means workers or the scheduler
# are down.
HEARTBEAT_STALE_SECONDS = 180


def check_database() -> str:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return "ok"
    except Exception:
        return "unavailable"


def check_redis() -> str:
    try:
        from kombu import Connection

        with Connection(settings.CELERY_BROKER_URL, connect_timeout=2) as conn:
            conn.ensure_connection(max_retries=1, timeout=2)
        return "ok"
    except Exception:
        return "unavailable"


def check_workers() -> tuple[str, int | None]:
    """'ok' when the heartbeat job ran recently, 'stale' when it stopped, 'unknown' when it
    has never been seen (for example a fresh install with no worker running yet)."""
    try:
        beat = cache.get(HEARTBEAT_KEY)
    except Exception:
        return "unknown", None
    if beat is None:
        return "unknown", None
    age = int(time.time() - float(beat))
    return ("ok" if age <= HEARTBEAT_STALE_SECONDS else "stale"), age


def readiness() -> dict[str, object]:
    database = check_database()
    redis = check_redis()
    workers, age = check_workers()
    checks = {"database": database, "redis": redis, "workers": workers}
    status = "ok" if all(v == "ok" for v in checks.values()) else "degraded"
    return {"status": status, **checks, "last_heartbeat_seconds_ago": age}
