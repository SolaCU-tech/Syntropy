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
from .serializers import (
    BatchEditSerializer,
    BatchSerializer,
    LedgerEditSerializer,
    LedgerPageSerializer,
    LedgerUploadSerializer,
)
from .services import (
    add_page,
    batch_pages,
    batch_summary,
    continue_batch,
    edit_batch,
    edit_page,
    to_import,
)


class _LedgerView(WorkspaceScopedAPIView):
    # Like spreadsheet imports, which a checked page becomes: owners and admins.
    required_action = Action.IMPORT_DATA

    def pages(self):
        return LedgerPage.objects.filter(workspace=self.workspace_context.workspace)

    def page(self, page_id) -> LedgerPage:
        page = self.pages().filter(pk=page_id).first()
        if page is None:
            raise NotFound("There's no such ledger page.")
        return page


class LedgerListView(_LedgerView):
    parser_classes = [MultiPartParser]

    @extend_schema(operation_id="ledgers_list", responses=LedgerPageSerializer(many=True))
    def get(self, request: Request, workspace_id: str) -> Response:
        from .services import _ssd

        pages = self.pages().defer("reading")[:200]
        setup = _ssd(self.workspace_context.workspace) is None
        data = LedgerPageSerializer(pages, many=True, context={"for_setup": setup}).data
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
        page = add_page(
            self.workspace_context.workspace,
            request.user,
            body.validated_data["image"],
            table_id=body.validated_data.get("table") or "",
            batch=body.validated_data.get("batch"),
        )
        return Response(LedgerPageSerializer(page).data, status=status.HTTP_201_CREATED)


class LedgerDetailView(_LedgerView):
    @extend_schema(operation_id="ledgers_retrieve", responses=LedgerPageSerializer)
    def get(self, request: Request, workspace_id: str, page_id: str) -> Response:
        return Response(LedgerPageSerializer(self.page(page_id)).data)

    @extend_schema(
        operation_id="ledgers_partial_update",
        request=LedgerEditSerializer,
        responses=LedgerPageSerializer,
    )
    def patch(self, request: Request, workspace_id: str, page_id: str) -> Response:
        """Correct cells, confirm flagged ones, remove or add rows, or change the table and
        which field each column fills."""
        body = LedgerEditSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        page = edit_page(self.page(page_id), body.validated_data)
        return Response(LedgerPageSerializer(page).data)

    @extend_schema(operation_id="ledgers_destroy", responses={204: None})
    def delete(self, request: Request, workspace_id: str, page_id: str) -> Response:
        from django.db import transaction

        from apps.ingestion.uploads import upload_storage

        page = self.page(page_id)
        key = page.storage_key
        page.delete()
        transaction.on_commit(lambda: upload_storage().delete(key))
        return Response(status=status.HTTP_204_NO_CONTENT)


class LedgerImportView(_LedgerView):
    @extend_schema(operation_id="ledgers_import", request=None, responses=LedgerPageSerializer)
    def post(self, request: Request, workspace_id: str, page_id: str) -> Response:
        """The checked page becomes an import, with the same checks as a spreadsheet's. During
        setup, before there are tables, it becomes one of the setup's files instead."""
        page = to_import(self.page(page_id), request.user)
        return Response(LedgerPageSerializer(page).data)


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


class _BatchView(_LedgerView):
    def pages_of(self, batch) -> list[LedgerPage]:
        pages = batch_pages(self.workspace_context.workspace, batch)
        if not pages:
            raise NotFound("There's no such batch of photos.")
        return pages

    def summary(self, batch) -> Response:
        ws = self.workspace_context.workspace
        return Response(BatchSerializer(batch_summary(ws, batch, self.pages_of(batch))).data)


class LedgerBatchView(_BatchView):
    """The photo review: photos added together, showing only what was flagged."""

    @extend_schema(operation_id="ledger_batches_retrieve", responses=BatchSerializer)
    def get(self, request: Request, workspace_id: str, batch: str) -> Response:
        return self.summary(batch)

    @extend_schema(
        operation_id="ledger_batches_partial_update",
        request=BatchEditSerializer,
        responses=BatchSerializer,
    )
    def patch(self, request: Request, workspace_id: str, batch: str) -> Response:
        """Correct or confirm flagged cells, keep or remove rows in doubt, or choose the table
        and fields for every page."""
        body = BatchEditSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        edit_batch(self.pages_of(batch), body.validated_data)
        return self.summary(batch)


class LedgerBatchContinueView(_BatchView):
    @extend_schema(operation_id="ledger_batches_continue", request=None, responses=BatchSerializer)
    def post(self, request: Request, workspace_id: str, batch: str) -> Response:
        """On to the data review: pages with the same columns become one setup file (during
        setup) or one import."""
        continue_batch(self.workspace_context.workspace, request.user, self.pages_of(batch))
        return self.summary(batch)
