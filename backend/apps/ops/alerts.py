"""Alerts when a background job keeps failing (Phase 3.5, Monitoring).

Each failure is counted per job name in the shared cache. When one job fails
``OPS_ALERT_FAILURES`` times within ``OPS_ALERT_WINDOW_SECONDS``, one alert goes out (then
nothing more for that job until the window has passed): an error-level log line, a Sentry
message (Sentry's alert rules can page or email from it) and, if ``OPS_ALERT_EMAILS`` is
set, a plain email sent directly so it still arrives when the job queue is the problem.
"""

import logging
import time

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail

from .monitoring import capture_message

logger = logging.getLogger("syntropy.alerts")


def record_failure(job_name: str, *, now: float | None = None) -> bool:
    """Count one failure of ``job_name``; return True if this failure raised an alert."""
    now = time.time() if now is None else now
    window = settings.OPS_ALERT_WINDOW_SECONDS
    key = f"ops:failures:{job_name}"
    recent = [t for t in (cache.get(key) or []) if now - t < window]
    recent.append(now)
    cache.set(key, recent, timeout=window)
    if len(recent) < settings.OPS_ALERT_FAILURES:
        return False
    # cache.add is atomic: of several workers failing at once, only one sends the alert.
    if not cache.add(f"ops:alerted:{job_name}", now, timeout=window):
        return False
    _alert(job_name, len(recent), window)
    return True


def _alert(job_name: str, failures: int, window: int) -> None:
    minutes = max(1, window // 60)
    message = f"Job '{job_name}' failed {failures} times in the last {minutes} minutes"
    logger.error(message, extra={"alert": "job_failing_repeatedly", "failures": failures})
    capture_message(message, level="error", alert="job_failing_repeatedly", job_name=job_name)
    recipients = settings.OPS_ALERT_EMAILS
    if recipients:
        try:
            send_mail(
                subject=f"[Syntropy alert] {message}",
                message=(
                    f"{message}.\n\nCheck the worker logs (search for job_name={job_name}) "
                    "and Sentry for the errors.\n"
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=recipients,
            )
        except Exception:
            logger.exception("Couldn't email the alert")
