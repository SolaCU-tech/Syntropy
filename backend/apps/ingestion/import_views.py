"""The Imports screen's API (spec section 15): history, add a file, choose, decide, run."""

from django.db.models import Count
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from apps.storage.models import BusinessRecord
from apps.storage.store import get_record_store
from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from . import imports
from .models import DataImport, GenerationJob
from .serializers import (
    ImportDecideSerializer,
    ImportDetailSerializer,
    ImportListSerializer,
    ImportUpdateSerializer,
    UploadSerializer,
)


def _ssd(workspace):
    try:
        return get_record_store(workspace).schema.ssd
    except Exception:
        return None


def _detail(imp: DataImport) -> dict:
    imports.annotate_detail(imp)
    return ImportDetailSerializer(imp, context={"ssd": _ssd(imp.workspace)}).data


def _setup(workspace) -> dict | None:
    job = (
        GenerationJob.objects.filter(workspace=workspace, activation_status="done")
        .order_by("-activated_at")
        .first()
    )
    if job is None or job.activated_at is None:
        return None
    user = job.activated_by
    records = sum((job.activation_report or {}).get("tables", {}).values())
    if not records:
        records = BusinessRecord.objects.filter(workspace=workspace).aggregate(n=Count("id"))["n"]
    return {
        "files": list(job.source_files.values_list("name", flat=True)),
        "records": records,
        "at": job.activated_at,
        "by": (user.get_full_name() or user.get_username()) if user else "",
    }


class ImportListView(WorkspaceScopedAPIView):
    required_action = Action.IMPORT_DATA
    parser_classes = [MultiPartParser]

    @extend_schema(operation_id="imports_list", responses=ImportListSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        workspace = self.workspace_context.workspace
        rows = DataImport.objects.filter(workspace=workspace).select_related("created_by")[:200]
        data = {"imports": list(rows), "setup": _setup(workspace)}
        return Response(ImportListSerializer(data, context={"ssd": _ssd(workspace)}).data)

    @extend_schema(
        operation_id="imports_create",
        request={"multipart/form-data": UploadSerializer},
        responses={201: ImportDetailSerializer},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        upload = UploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        imp = imports.create_import(
            self.workspace_context.workspace, request.user, upload.validated_data["file"]
        )
        return Response(_detail(imp), status=status.HTTP_201_CREATED)


class _ImportView(WorkspaceScopedAPIView):
    required_action = Action.IMPORT_DATA
    parser_classes = [JSONParser]

    def _import(self, import_id) -> DataImport:
        return get_object_or_404(
            DataImport.objects.select_related("source_file", "workspace", "created_by"),
            pk=import_id,
            workspace=self.workspace_context.workspace,
        )


class ImportDetailView(_ImportView):
    @extend_schema(operation_id="imports_retrieve", responses=ImportDetailSerializer)
    def get(self, request: Request, workspace_id: str, import_id: str) -> Response:
        return Response(_detail(self._import(import_id)))

    @extend_schema(
        operation_id="imports_update",
        request=ImportUpdateSerializer,
        responses=ImportDetailSerializer,
    )
    def patch(self, request: Request, workspace_id: str, import_id: str) -> Response:
        data = ImportUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        imp = imports.change_import(self._import(import_id), dict(data.validated_data))
        return Response(_detail(imp))

    @extend_schema(operation_id="imports_delete", responses={204: None})
    def delete(self, request: Request, workspace_id: str, import_id: str) -> Response:
        imports.discard(self._import(import_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ImportDecideView(_ImportView):
    @extend_schema(
        operation_id="imports_decide",
        request=ImportDecideSerializer,
        responses=ImportDetailSerializer,
    )
    def post(self, request: Request, workspace_id: str, import_id: str) -> Response:
        data = ImportDecideSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        imp = imports.decide(self._import(import_id), data.validated_data["decisions"])
        return Response(_detail(imp))


class ImportRunView(_ImportView):
    """Queue the import. Returns at once; poll the import until ``done`` or ``failed``."""

    @extend_schema(
        operation_id="imports_run", request=None, responses={202: ImportDetailSerializer}
    )
    def post(self, request: Request, workspace_id: str, import_id: str) -> Response:
        imp = imports.start_import(self._import(import_id), request.user)
        imp.refresh_from_db()
        return Response(_detail(imp), status=status.HTTP_202_ACCEPTED)
