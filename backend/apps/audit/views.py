"""Activity: the workspace's audit timeline (spec sections 11 and 18)."""

from uuid import UUID

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response

from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from .models import AuditEvent
from .serializers import AuditEventSerializer, AuditPageSerializer

GROUPS = {
    "records": ["record_created", "record_updated", "record_deleted"],
    "imports": ["import", "activated"],
    "structure": [
        "schema_published",
        "change_applied",
        "change_failed",
        "change_declined",
        "change_undone",
    ],
    "sync": ["sync_conflict"],
    "members": [
        "member_invited",
        "member_joined",
        "member_changed",
        "member_removed",
        "invite_revoked",
    ],
    "reports": ["report_saved", "report_deleted"],
    "exports": ["exported"],
    "settings": ["settings_changed"],
}


class ActivityPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


class ActivityView(WorkspaceScopedAPIView):
    required_action = Action.VIEW_WORKSPACE

    @extend_schema(
        operation_id="activity_list",
        parameters=[
            OpenApiParameter("group", str, enum=list(GROUPS), description="A kind of event."),
            OpenApiParameter("record", str, description="Only this record's history."),
            OpenApiParameter("actor", int, description="Only this person's actions."),
            OpenApiParameter("page", int),
        ],
        responses=AuditPageSerializer,
    )
    def get(self, request: Request, workspace_id: str) -> Response:
        context = self.workspace_context
        events = AuditEvent.objects.filter(workspace=context.workspace).select_related("actor")
        allowed = context.allowed_tables
        if allowed is not None:
            # A member limited to some tables sees what happened in those tables only.
            events = events.filter(table_id__in=allowed)
        if not context.can(Action.MANAGE_MEMBERS):
            events = events.exclude(kind__in=GROUPS["members"])
        params = request.query_params
        if params.get("group") in GROUPS:
            events = events.filter(kind__in=GROUPS[params["group"]])
        if params.get("record"):
            try:
                events = events.filter(record_id=UUID(params["record"]))
            except ValueError:
                events = events.none()
        if params.get("actor", "").isdigit():
            events = events.filter(actor_id=int(params["actor"]))
        paginator = ActivityPagination()
        page = paginator.paginate_queryset(events, request, view=self)
        return paginator.get_paginated_response(AuditEventSerializer(page, many=True).data)
