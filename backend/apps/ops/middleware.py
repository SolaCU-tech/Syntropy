import logging
import re
import time
import uuid

from . import context
from .monitoring import set_tag

logger = logging.getLogger("syntropy.request")

_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class RequestContextMiddleware:
    """Gives every request an ID (or keeps a sane one from ``X-Request-ID``), logs one line
    per request (method, path without the query string, status, duration) and returns the ID
    in the ``X-Request-ID`` header so a user's report can be matched to the logs."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.headers.get("X-Request-ID", "")
        rid = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        started = time.monotonic()
        with context.bound(request_id=rid, workspace_id=None, job_id=None, job_name=None):
            set_tag("request_id", rid)
            response = self.get_response(request)
            response["X-Request-ID"] = rid
            if not request.path.startswith("/api/health/"):
                user = getattr(request, "user", None)
                logger.info(
                    "%s %s %s",
                    request.method,
                    request.path,
                    response.status_code,
                    extra={
                        "method": request.method,
                        "path": request.path,
                        "status": response.status_code,
                        "duration_ms": round((time.monotonic() - started) * 1000, 1),
                        "user_id": user.pk if user is not None and user.is_authenticated else None,
                    },
                )
        return response
