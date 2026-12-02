"""Error tracking with Sentry (Phase 3.5, Operations providers in section 23).

Off unless ``SENTRY_DSN`` is set. When on, it reports unhandled errors from Django and Celery,
tagged with the workspace, request and job IDs, and is configured so that business record
values never leave the server:

* no request bodies, cookies, query strings or user details (``data_collection``);
* no local variables in stack frames (they would hold record values);
* no Celery task arguments, and a ``before_send`` scrubber as a second line of defence.
"""

import logging
from typing import Any

from django.conf import settings

logger = logging.getLogger(__name__)

_SCRUBBED = "[removed]"


def _scrub(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any] | None:
    request = event.get("request")
    if isinstance(request, dict):
        for key in ("data", "cookies", "query_string", "env"):
            request.pop(key, None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                k: v
                for k, v in headers.items()
                if k.lower() in {"user-agent", "x-request-id", "content-type", "accept"}
            }
    event.pop("user", None)
    extra = event.get("extra")
    if isinstance(extra, dict):
        # The Celery integration puts task arguments under extra["celery-job"].
        job = extra.get("celery-job")
        if isinstance(job, dict):
            job["args"] = _SCRUBBED
            job["kwargs"] = _SCRUBBED
    for exc in (event.get("exception") or {}).get("values", []) or []:
        for frame in (exc.get("stacktrace") or {}).get("frames", []) or []:
            frame.pop("vars", None)
    return event


# Root spans worth tracing: web requests and background jobs. Anything else (a management
# command's database queries, for example) would otherwise become dozens of stray traces.
_TRACED_ROOT_OPS = ("http.server", "queue.process", "queue.task")


def _traces_sampler(sampling_context: dict[str, Any]) -> float:
    parent = sampling_context.get("parent_sampled")
    if parent is not None:
        return float(parent)  # follow the caller's decision, so traces stay whole
    op = (sampling_context.get("transaction_context") or {}).get("op") or ""
    if op.startswith(_TRACED_ROOT_OPS):
        return settings.SENTRY_TRACES_SAMPLE_RATE
    return 0.0


def init_sentry() -> bool:
    dsn = getattr(settings, "SENTRY_DSN", "")
    if not dsn:
        return False
    import sentry_sdk
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=dsn,
        environment=settings.SENTRY_ENVIRONMENT,
        # The SDK reads SENTRY_RELEASE or the git commit for the release.
        integrations=[
            DjangoIntegration(),
            CeleryIntegration(monitor_beat_tasks=False),
            # Warnings and errors go to Sentry as logs next to the errors they belong to.
            LoggingIntegration(level=logging.WARNING, event_level=logging.ERROR),
        ],
        traces_sampler=_traces_sampler,
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
        max_request_body_size="never",
        before_send=_scrub,
    )
    return True


def set_tag(key: str, value: str | None) -> None:
    """Tag the current request's or job's error reports. A no-op when Sentry is off."""
    try:
        import sentry_sdk

        if sentry_sdk.is_initialized():
            sentry_sdk.set_tag(key, value or "-")
    except Exception:  # monitoring must never break the request
        logger.debug("Couldn't set Sentry tag %s", key, exc_info=True)


def capture_message(message: str, *, level: str = "error", **tags: str) -> str | None:
    """Send a message to Sentry (used for alerts). Returns the event ID, or None when off."""
    import sentry_sdk

    if not sentry_sdk.is_initialized():
        return None
    with sentry_sdk.new_scope() as scope:
        for key, value in tags.items():
            scope.set_tag(key, value)
        return sentry_sdk.capture_message(message, level=level)


def capture_exception(exc: BaseException) -> str | None:
    import sentry_sdk

    if not sentry_sdk.is_initialized():
        return None
    return sentry_sdk.capture_exception(exc)


def flush(timeout: float = 5.0) -> None:
    import sentry_sdk

    if sentry_sdk.is_initialized():
        sentry_sdk.flush(timeout=timeout)
