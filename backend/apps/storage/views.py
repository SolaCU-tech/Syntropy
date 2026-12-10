"""Record endpoints: browse, create, read, edit and delete records of one logical table.

Every request goes through the workspace resolver (WorkspaceScopedAPIView) and then the
record store, which is bound to the resolved workspace. Paths follow spec section 11.
"""

from django.db.models import Count, Max
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.exceptions import ErrorSerializer
from apps.query.compiler import titles_readable
from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action
from apps.tenancy.resolver import TableNotFound, WorkspacePermissionDenied

from . import errors, fills, flags
from .filters import (
    FilterError,
    apply_filters,
    apply_ordering,
    apply_search,
    parse_filter_param,
)
from .models import BusinessRecord
from .serializers import (
    LookupItemSerializer,
    RecordConflictSerializer,
    RecordCreateSerializer,
    RecordDeletedSerializer,
    RecordDeleteQuerySerializer,
    RecordDetailSerializer,
    RecordFlagSerializer,
    RecordOriginSerializer,
    RecordPageSerializer,
    RecordSerializer,
    RecordUpdateSerializer,
    TableSummarySerializer,
)
from .store import JsonbRecordStore, get_record_store

_STATUS = {
    errors.NoActiveSchema: status.HTTP_404_NOT_FOUND,
    errors.UnknownTable: status.HTTP_404_NOT_FOUND,
    errors.RecordNotFound: status.HTTP_404_NOT_FOUND,
    errors.RecordValidationError: status.HTTP_400_BAD_REQUEST,
    errors.ImportValidationError: status.HTTP_400_BAD_REQUEST,
    errors.InvalidReference: status.HTTP_400_BAD_REQUEST,
    errors.DuplicateValue: status.HTTP_409_CONFLICT,
    errors.RecordExists: status.HTTP_409_CONFLICT,
    errors.RecordInUse: status.HTTP_409_CONFLICT,
    errors.VersionConflict: status.HTTP_409_CONFLICT,
}

_ERROR = OpenApiResponse(ErrorSerializer)


class RecordPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


class StorageErrorMixin:
    """Turns record-store errors into the standard error shape with the right status."""

    def handle_exception(self, exc: Exception) -> Response:
        if isinstance(exc, FilterError):
            body = {
                "code": "invalid_filter",
                "message": "That filter can't be used.",
                "details": exc.details,
            }
            return Response(body, status=status.HTTP_400_BAD_REQUEST)
        if isinstance(exc, errors.StorageError):
            body = {"code": exc.code, "message": exc.message}
            if exc.details:
                body["details"] = exc.details
            if isinstance(exc, errors.VersionConflict):
                body["current"] = RecordSerializer(exc.current).data
            return Response(body, status=_STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST))
        return super().handle_exception(exc)  # type: ignore[misc]


class _RecordView(StorageErrorMixin, WorkspaceScopedAPIView):
    _actions = {
        "GET": Action.VIEW_WORKSPACE,
        "POST": Action.EDIT_RECORDS,
        "PATCH": Action.EDIT_RECORDS,
        # Delete permission depends on who created the record; checked in the handler.
        "DELETE": Action.VIEW_WORKSPACE,
    }

    @property
    def required_action(self) -> Action:  # type: ignore[override]
        return self._actions.get(self.request.method, Action.VIEW_WORKSPACE)

    def initial(self, request: Request, *args, **kwargs) -> None:
        super().initial(request, *args, **kwargs)
        self.workspace_context.require_table(kwargs["table_id"])

    @property
    def store(self) -> JsonbRecordStore:
        return get_record_store(self.workspace_context.workspace)


class RecordListView(_RecordView):
    """Browse a table's records (newest first unless sorted) and create new ones."""

    @extend_schema(
        operation_id="records_list",
        parameters=[
            OpenApiParameter("page", int, description="Page number, from 1."),
            OpenApiParameter("page_size", int, description="Up to 200; default 50."),
            OpenApiParameter(
                "filter",
                str,
                description='JSON filter tree: {"all": [{"field": "fld_x", "op": "gte", '
                '"value": "1000"}]}. Operators depend on the field type.',
            ),
            OpenApiParameter("search", str, description="Text to find in the text fields."),
            OpenApiParameter(
                "ordering",
                str,
                description="A field ID, created_at or updated_at; prefix - for descending.",
            ),
            OpenApiParameter(
                "needs_check", bool, description="true: only records flagged Needs check."
            ),
        ],
        responses={200: RecordPageSerializer, 400: _ERROR, 404: _ERROR},
    )
    def get(self, request: Request, workspace_id: str, table_id: str) -> Response:
        store = self.store
        table = store.schema.table(table_id)
        qs = store.queryset(table_id)
        qs = apply_filters(
            store.schema, table, qs, parse_filter_param(request.query_params.get("filter"))
        )
        qs = apply_search(table, qs, request.query_params.get("search"))
        qs = apply_ordering(table, qs, request.query_params.get("ordering"), store.schema)
        if request.query_params.get("needs_check") in ("true", "1"):
            qs = flags.only_flagged(store.workspace, qs)
        paginator = RecordPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        records = store.hydrate(table_id, page)
        context = {"flagged": flags.flagged_ids(store.workspace, [r.id for r in records])}
        return paginator.get_paginated_response(
            RecordSerializer(records, many=True, context=context).data
        )

    @extend_schema(
        operation_id="records_create",
        request=RecordCreateSerializer,
        responses={201: RecordSerializer, 400: _ERROR, 404: _ERROR, 409: _ERROR},
    )
    def post(self, request: Request, workspace_id: str, table_id: str) -> Response:
        body = RecordCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        record = self.store.create(
            table_id,
            body.validated_data["values"],
            record_id=body.validated_data.get("id"),
            actor=request.user,
        )
        return Response(RecordSerializer(record).data, status=status.HTTP_201_CREATED)


class RecordPreviewSerializer(serializers.Serializer):
    values = serializers.DictField(help_text="What has been typed so far, keyed by field ID.")


class RecordPreviewView(_RecordView):
    """Worked-out values (ADR-32) for a record being typed in, for the form to show."""

    @extend_schema(
        operation_id="records_preview",
        request=RecordPreviewSerializer,
        responses={200: RecordPreviewSerializer, 404: _ERROR},
    )
    def post(self, request: Request, workspace_id: str, table_id: str) -> Response:
        body = RecordPreviewSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        store = self.store
        table = store.schema.table(table_id)
        shown = fills.preview(
            store.workspace, store.schema.ssd, table, body.validated_data["values"]
        )
        return Response({"values": shown})


class RecordDetailView(_RecordView):
    """Read, edit or delete one record."""

    @extend_schema(
        operation_id="records_retrieve", responses={200: RecordDetailSerializer, 404: _ERROR}
    )
    def get(self, request: Request, workspace_id: str, table_id: str, record_id) -> Response:
        return Response(detail_body(self.store, table_id, record_id))

    @extend_schema(
        operation_id="records_partial_update",
        request=RecordUpdateSerializer,
        responses={
            200: RecordSerializer,
            400: _ERROR,
            404: _ERROR,
            409: OpenApiResponse(
                RecordConflictSerializer,
                description="Stale version (with the current record) or a duplicate value.",
            ),
        },
    )
    def patch(self, request: Request, workspace_id: str, table_id: str, record_id) -> Response:
        body = RecordUpdateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        record = self.store.update(
            table_id,
            record_id,
            body.validated_data["values"],
            expected_version=body.validated_data["version"],
            actor=request.user,
        )
        return Response(RecordSerializer(record).data)

    @extend_schema(
        operation_id="records_destroy",
        parameters=[RecordDeleteQuerySerializer],
        responses={200: RecordDeletedSerializer, 403: _ERROR, 404: _ERROR, 409: _ERROR},
    )
    def delete(self, request: Request, workspace_id: str, table_id: str, record_id) -> Response:
        query = RecordDeleteQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        store = self.store
        context = self.workspace_context
        if not context.can(Action.DELETE_ANY_RECORD):
            record = store.get(table_id, record_id)
            own = record.created_by_id == request.user.pk
            if not (own and context.can(Action.DELETE_OWN_RECORDS)):
                raise WorkspacePermissionDenied()
        deleted = store.delete(
            table_id,
            record_id,
            expected_version=query.validated_data.get("version"),
            actor=request.user,
        )
        return Response({"deleted": [str(d) for d in deleted]})


def detail_body(store: JsonbRecordStore, table_id: str, record_id) -> dict:
    """A record with its open flags and origin (RecordDetailSerializer's shape)."""
    record = store.get(table_id, record_id)
    open_flags = flags.record_flags(store.workspace, record.id)
    origin = flags.record_origin(store.workspace, record.id)
    context = {"flagged": {record.id} if open_flags else set()}
    body = dict(RecordSerializer(record, context=context).data)
    body["flags"] = RecordFlagSerializer(open_flags, many=True).data
    body["origin"] = RecordOriginSerializer(origin).data if origin else None
    return body


class RecordCheckView(_RecordView):
    """ "Mark as checked": close the record's Needs check flag."""

    _actions = {"POST": Action.EDIT_RECORDS}

    @extend_schema(
        operation_id="records_mark_checked",
        request=None,
        responses={200: RecordDetailSerializer, 404: _ERROR},
    )
    def post(self, request: Request, workspace_id: str, table_id: str, record_id) -> Response:
        store = self.store
        record = store.get(table_id, record_id)
        flags.resolve_flags(store.workspace, record.id, request.user)
        return Response(detail_body(store, table_id, record_id))


class TableSummaryView(StorageErrorMixin, WorkspaceScopedAPIView):
    """Record count and last change for every table in the active schema (Tables index)."""

    @extend_schema(operation_id="tables_list", responses={200: TableSummarySerializer(many=True)})
    def get(self, request: Request, workspace_id: str) -> Response:
        store = get_record_store(self.workspace_context.workspace)
        stats = {
            row["table_id"]: row
            for row in BusinessRecord.objects.filter(workspace=store.workspace)
            .values("table_id")
            .annotate(record_count=Count("id"), last_updated=Max("updated_at"))
        }
        flagged = flags.flag_counts(store.workspace)
        body = [
            {
                "table_id": t.id,
                "record_count": stats.get(t.id, {}).get("record_count", 0),
                "needs_check_count": flagged.get(t.id, 0),
                "last_updated": stats.get(t.id, {}).get("last_updated"),
            }
            for t in store.schema.ssd.tables
            if self.workspace_context.can_see_table(t.id)
        ]
        return Response(TableSummarySerializer(body, many=True).data)


MAX_LOOKUP = 5000


class LookupView(StorageErrorMixin, WorkspaceScopedAPIView):
    """IDs and titles of a table's records, for link pickers and the offline cache."""

    @extend_schema(
        operation_id="records_lookup",
        parameters=[
            OpenApiParameter("search", str, description="Text to find in the text fields."),
            OpenApiParameter("limit", int, description=f"Up to {MAX_LOOKUP}; default 50."),
        ],
        responses={200: LookupItemSerializer(many=True), 404: _ERROR},
    )
    def get(self, request: Request, workspace_id: str, table_id: str) -> Response:
        store = get_record_store(self.workspace_context.workspace)
        table = store.schema.table(table_id)
        # Names of linked records (a sale's customer) are visible to members of the linking
        # table, so link pickers work; the records themselves stay hidden.
        if table.id not in titles_readable(store.schema.ssd, self.workspace_context.allowed_tables):
            raise TableNotFound()
        try:
            limit = int(request.query_params.get("limit", 50))
        except ValueError:
            limit = 50
        limit = max(1, min(limit, MAX_LOOKUP))
        title = next((f.id for f in table.fields if f.display_role == "title"), None)
        qs = apply_search(table, store.queryset(table_id), request.query_params.get("search"))
        qs = apply_ordering(table, qs, title)
        rows = qs.values("id", "data", "version")[:limit]
        body = [
            {
                "id": r["id"],
                "title": r["data"].get(title) if title else None,
                "version": r["version"],
            }
            for r in rows
        ]
        return Response(LookupItemSerializer(body, many=True).data)
