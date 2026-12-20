"""POST a query AST, get the answer (spec sections 10 and 11)."""

from django.conf import settings
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.core.exceptions import ErrorSerializer
from apps.storage.errors import StorageError
from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from .compiler import QueryError
from .engine import run_query
from .serializers import (
    AskExamplesSerializer,
    AskRequestSerializer,
    AskResponseSerializer,
    QueryRequestSerializer,
    QueryResultSerializer,
)


class QueryView(WorkspaceScopedAPIView):
    required_action = Action.ASK_AND_RUN_REPORTS
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "query"

    @extend_schema(
        operation_id="query_run",
        request=QueryRequestSerializer,
        responses={200: QueryResultSerializer, 400: OpenApiResponse(ErrorSerializer)},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        body = QueryRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            result = run_query(
                self.workspace_context.workspace,
                body.validated_data["query"],
                allowed_tables=self.workspace_context.allowed_tables,
            )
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


class AskView(WorkspaceScopedAPIView):
    """A plain-English question in, the query and its answer out (spec section 19).

    Only the structure goes to the AI model. Its query is validated and run like any other;
    the answer comes back with the query so the owner can see and edit what was computed.
    """

    required_action = Action.ASK_AND_RUN_REPORTS
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "ask"

    @extend_schema(
        operation_id="ask",
        request=AskRequestSerializer,
        responses={
            200: AskResponseSerializer,
            400: OpenApiResponse(ErrorSerializer),
            503: OpenApiResponse(ErrorSerializer),
        },
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        from apps.ai.ask import translate
        from apps.ai.client import BudgetExceeded
        from apps.ai.providers import ProviderError
        from apps.storage.schema import active_schema

        from .engine import workspace_today

        body = AskRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        question = body.validated_data["question"]
        workspace = self.workspace_context.workspace
        try:
            schema = active_schema(workspace)
        except StorageError as exc:
            return Response(
                {"code": exc.code, "message": exc.message, "details": exc.details or {}},
                status=status.HTTP_404_NOT_FOUND,
            )
        today = workspace_today(workspace)
        if asked_today(workspace) >= settings.ASK_QUESTIONS_PER_DAY:
            return Response(
                {
                    "code": "ask_quota",
                    "message": "This workspace has asked its questions for today. Ask again "
                    "tomorrow, or build the question with the query builder.",
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        try:
            outcome = translate(
                workspace,
                schema,
                question,
                today=today,
                timezone=workspace.timezone,
                allowed_tables=self.workspace_context.allowed_tables,
            )
        except BudgetExceeded:
            return Response(
                {
                    "code": "ai_budget_exceeded",
                    "message": "This workspace has used its AI allowance. You can still build "
                    "the question with the query builder.",
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        except ProviderError:
            return Response(
                {
                    "code": "ai_unavailable",
                    "message": "Ask isn't available right now. Try again in a minute, or build "
                    "the question with the query builder.",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        result = None
        if outcome.query is not None:
            try:
                result = run_query(
                    workspace,
                    outcome.query,
                    today=today,
                    allowed_tables=self.workspace_context.allowed_tables,
                ).as_dict()
            except QueryError as exc:
                return Response(
                    {
                        "code": "invalid_query",
                        "message": "That question can't be answered as asked.",
                        "details": exc.details,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            from apps.changes.reportideas import remember

            # Kept so a question asked again and again can be suggested as a report.
            remember(workspace, question, outcome, request.user)
        return Response(
            AskResponseSerializer(
                {
                    "outcome": outcome.outcome,
                    "question": question,
                    "interpretation": outcome.interpretation,
                    "title": outcome.title,
                    "chart": outcome.chart,
                    "query": outcome.query,
                    "result": result,
                    "clarify_question": outcome.clarify_question,
                    "options": outcome.options,
                    "message": outcome.message,
                    "substitution": outcome.substitution,
                }
            ).data
        )


class AskExamplesView(WorkspaceScopedAPIView):
    required_action = Action.ASK_AND_RUN_REPORTS

    @extend_schema(operation_id="ask_examples", responses=AskExamplesSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        from apps.ai.ask import examples
        from apps.storage.schema import active_schema

        from .compiler import visible_ssd

        try:
            ssd = active_schema(self.workspace_context.workspace).ssd
        except StorageError:
            return Response({"examples": []})
        ssd = visible_ssd(ssd, self.workspace_context.allowed_tables)
        return Response({"examples": examples(ssd) if ssd.tables else []})


def asked_today(workspace) -> int:
    from datetime import datetime, time
    from zoneinfo import ZoneInfo

    from apps.ai.models import AIUsage

    from .engine import workspace_today

    zone = ZoneInfo(workspace.timezone)
    start = datetime.combine(workspace_today(workspace), time.min, zone)
    return AIUsage.objects.filter(workspace=workspace, purpose="ask", created_at__gte=start).count()
