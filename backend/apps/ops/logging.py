"""Structured JSON logs: one JSON object per line on stdout, with the context IDs attached.

Log messages describe what happened, never record values: write "imported 120 records",
not the records themselves.
"""

import json
import logging
from datetime import UTC, datetime

from . import context

_STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}
_CONTEXT_KEYS = ("request_id", "workspace_id", "job_id", "job_name")


_REDACTED = "[not logged]"


class ContextFilter(logging.Filter):
    """Copies the current request, workspace and job IDs onto every record, and removes job
    arguments and results from Celery's own log lines (they can hold record values or the
    one-time links in an email)."""

    def filter(self, record: logging.LogRecord) -> bool:
        for key, value in context.current().items():
            if getattr(record, key, None) is None:
                setattr(record, key, value or "-")
        data = getattr(record, "data", None)
        if record.name.startswith("celery") and isinstance(data, dict):
            record.data = {
                k: (_REDACTED if k in {"args", "kwargs", "return_value"} else v)
                for k, v in data.items()
            }
            if record.name == "celery.app.trace" and "return_value" in data:
                record.msg = "Task %(name)s[%(id)s] succeeded in %(runtime)ss"
                record.args = record.data
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in _CONTEXT_KEYS:
            value = getattr(record, key, None)
            if value not in (None, "-"):
                entry[key] = value
        # Anything passed with ``extra={...}`` becomes a top-level field.
        for key, value in vars(record).items():
            if key not in _STANDARD and key not in _CONTEXT_KEYS and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str, ensure_ascii=False)
