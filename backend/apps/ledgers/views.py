"""Ledger pages: add a photo, follow its reading, see the photo (Phase 7)."""

from django.http import FileResponse
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.parsers import MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from .models import LedgerPage
from .serializers import LedgerPageSerializer, LedgerUploadSerializer
from .services import add_page


class _LedgerView(WorkspaceScopedAPIView):
    required_action = Action.EDIT_RECORDS

    def pages(self):
        ctx = self.workspace_context
        pages = LedgerPage.objects.filter(workspace=ctx.workspace)
        if ctx.allowed_tables is not None:
            pages = pages.filter(table_id__in=ctx.allowed_tables, uploaded_by=self.request.user)
        return pages

    def page(self, page_id) -> LedgerPage:
        page = self.pages().filter(pk=page_id).first()
        if page is None:
            raise NotFound("There's no such ledger page.")
        return page


class LedgerListView(_LedgerView):
    parser_classes = [MultiPartParser]

    @extend_schema(operation_id="ledgers_list", responses=LedgerPageSerializer(many=True))
    def get(self, request: Request, workspace_id: str) -> Response:
        pages = self.pages().defer("reading")[:200]
        data = LedgerPageSerializer(pages, many=True).data
        for item in data:
            item["reading"] = None  # the list stays light; open a page for its reading
        return Response(data)

    @extend_schema(
        operation_id="ledgers_create",
        request={"multipart/form-data": LedgerUploadSerializer},
        responses={201: LedgerPageSerializer},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        body = LedgerUploadSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        ctx = self.workspace_context
        table = body.validated_data.get("table") or ""
        if ctx.allowed_tables is not None and not table:
            table = next(iter(sorted(ctx.allowed_tables)), "")
        page = add_page(
            ctx.workspace,
            request.user,
            body.validated_data["image"],
            table_id=table,
            can_see=ctx.can_see_table,
        )
        return Response(LedgerPageSerializer(page).data, status=status.HTTP_201_CREATED)


class LedgerDetailView(_LedgerView):
    @extend_schema(operation_id="ledgers_retrieve", responses=LedgerPageSerializer)
    def get(self, request: Request, workspace_id: str, page_id: str) -> Response:
        return Response(LedgerPageSerializer(self.page(page_id)).data)

    @extend_schema(operation_id="ledgers_destroy", responses={204: None})
    def delete(self, request: Request, workspace_id: str, page_id: str) -> Response:
        from django.db import transaction

        from apps.ingestion.uploads import upload_storage

        page = self.page(page_id)
        key = page.storage_key
        page.delete()
        transaction.on_commit(lambda: upload_storage().delete(key))
        return Response(status=status.HTTP_204_NO_CONTENT)


class LedgerImageView(_LedgerView):
    @extend_schema(
        operation_id="ledgers_image", responses={(200, "image/jpeg"): OpenApiTypes.BINARY}
    )
    def get(self, request: Request, workspace_id: str, page_id: str):
        from apps.ingestion.uploads import upload_storage

        page = self.page(page_id)
        response = FileResponse(
            upload_storage().open(page.storage_key, "rb"), content_type="image/jpeg"
        )
        response["Cache-Control"] = "private, max-age=3600"
        return response
