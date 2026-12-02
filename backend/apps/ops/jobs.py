"""Building blocks for background jobs that act on one workspace.

Every scheduled job that touches business data runs per workspace and carries only the
workspace ID. When the job starts, it looks the workspace up again (it may have been
archived since the job was queued) and binds it to the logs and error reports, so a job can
never act on a workspace that no longer exists or leak one workspace's context into another
(Phase 3.5, Scheduling).
"""

import functools
import logging
from collections.abc import Callable
from typing import Any

from celery import shared_task
from django.core.exceptions import ValidationError as DjangoValidationError

from apps.tenancy.models import Workspace

from .context import bind_workspace

logger = logging.getLogger("syntropy.jobs")


def load_workspace(workspace_id: object) -> Workspace | None:
    """The workspace if it still exists and isn't archived, else None."""
    try:
        return (
            Workspace.objects.exclude(status=Workspace.Status.ARCHIVED)
            .filter(pk=workspace_id)
            .first()
        )
    except (DjangoValidationError, ValueError, TypeError):  # a malformed ID is a skip
        return None


def workspace_job(name: str, **task_options: Any) -> Callable:
    """Declare a Celery task whose first argument is a workspace ID.

    The decorated function receives the revalidated ``Workspace`` instead of the ID::

        @workspace_job("syntropy.insights.refresh_workspace")
        def refresh_workspace(workspace): ...

        refresh_workspace.delay(str(workspace.id))
    """

    def decorator(fn: Callable[..., Any]) -> Any:
        @shared_task(name=name, **task_options)
        @functools.wraps(fn)
        def run(workspace_id: str, *args: Any, **kwargs: Any) -> Any:
            workspace = load_workspace(workspace_id)
            if workspace is None:
                logger.info(
                    "Skipped %s: the workspace no longer exists or is archived",
                    name,
                    extra={"skipped_workspace_id": str(workspace_id)},
                )
                return {"skipped": True}
            bind_workspace(workspace.id)
            return fn(workspace, *args, **kwargs)

        return run

    return decorator
