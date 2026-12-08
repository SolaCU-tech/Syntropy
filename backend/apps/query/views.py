"""POST a query AST, get the answer (spec sections 10 and 11)."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.exceptions import ErrorSerializer
from apps.storage.errors import StorageError
from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from .compiler import QueryError
from .engine import run_query
from .serializers import QueryRequestSerializer, QueryResultSerializer


class QueryView(WorkspaceScopedAPIView):
    required_action = Action.ASK_AND_RUN_REPORTS

    @extend_schema(
        operation_id="query_run",
        request=QueryRequestSerializer,
        responses={200: QueryResultSerializer, 400: OpenApiResponse(ErrorSerializer)},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        body = QueryRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            result = run_query(self.workspace_context.workspace, body.validated_data["query"])
        except QueryError as exc:
            return Response(
                {
                    "code": "invalid_query",
                    "message": "That question can't be answered as asked.",
                    "details": exc.details,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except StorageError as exc:
            return Response(
                {"code": exc.code, "message": exc.message, "details": exc.details or {}},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(QueryResultSerializer(result.as_dict()).data)
