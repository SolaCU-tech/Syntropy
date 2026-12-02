"""Celery signal handlers: job context, one log line per job start and finish, and failure
counting for alerts."""

import logging
import time

from celery.signals import task_failure, task_postrun, task_prerun, task_retry

from . import context
from .alerts import record_failure
from .monitoring import set_tag

logger = logging.getLogger("syntropy.jobs")

_started: dict[str, float] = {}


@task_prerun.connect
def _job_started(task_id=None, task=None, **kwargs) -> None:
    context.job_id.set(task_id)
    context.job_name.set(task.name if task else None)
    context.workspace_id.set(None)
    set_tag("job_id", task_id)
    set_tag("job_name", task.name if task else None)
    _started[task_id] = time.monotonic()
    logger.info("Job started")


@task_postrun.connect
def _job_finished(task_id=None, task=None, state=None, **kwargs) -> None:
    started = _started.pop(task_id, None)
    duration = round((time.monotonic() - started) * 1000, 1) if started else None
    logger.info("Job finished", extra={"state": state, "duration_ms": duration})
    context.job_id.set(None)
    context.job_name.set(None)
    context.workspace_id.set(None)


@task_retry.connect
def _job_retrying(request=None, reason=None, **kwargs) -> None:
    logger.warning("Job will retry", extra={"reason": type(reason).__name__ if reason else None})


@task_failure.connect
def _job_failed(task_id=None, exception=None, sender=None, **kwargs) -> None:
    name = getattr(sender, "name", "unknown")
    logger.error(
        "Job failed",
        extra={"error_type": type(exception).__name__ if exception else None},
    )
    record_failure(name)
