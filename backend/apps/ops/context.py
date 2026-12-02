"""Per-request and per-job context: the IDs every log line and error report carries.

Context variables work for both threads (runserver, gunicorn) and Celery tasks, and are
reset at the end of each request or task so nothing leaks into the next one.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
workspace_id: ContextVar[str | None] = ContextVar("workspace_id", default=None)
job_id: ContextVar[str | None] = ContextVar("job_id", default=None)
job_name: ContextVar[str | None] = ContextVar("job_name", default=None)

_ALL = {
    "request_id": request_id,
    "workspace_id": workspace_id,
    "job_id": job_id,
    "job_name": job_name,
}


def current() -> dict[str, str | None]:
    return {name: var.get() for name, var in _ALL.items()}


def bind_workspace(value: object) -> None:
    """Record which workspace the current request or job is acting in, for logs and Sentry."""
    from .monitoring import set_tag

    text = str(value) if value is not None else None
    workspace_id.set(text)
    set_tag("workspace_id", text)


@contextmanager
def bound(**values: str | None) -> Iterator[None]:
    """Set some context IDs for the duration of a block, then restore the previous ones."""
    tokens = [(_ALL[name], _ALL[name].set(value)) for name, value in values.items()]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)
