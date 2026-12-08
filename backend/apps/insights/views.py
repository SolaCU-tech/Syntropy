"""Insight cards and the Home KPI row (spec sections 11, 18 and 19)."""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response

from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from . import services
from .kpis import kpis
from .models import Insight
from .serializers import InsightSerializer, KpiSerializer, SnoozeSerializer


class _Base(WorkspaceScopedAPIView):
    required_action = Action.ASK_AND_RUN_REPORTS

    def card(self, insight_id) -> Insight:
        return get_object_or_404(Insight, pk=insight_id, workspace=self.workspace_context.workspace)


class InsightListView(_Base):
    @extend_schema(operation_id="insights_list", responses=InsightSerializer(many=True))
    def get(self, request: Request, workspace_id: str) -> Response:
        cards = services.visible(self.workspace_context.workspace)
        return Response(InsightSerializer(cards, many=True).data)


class InsightRefreshView(_Base):
    """Run the detectors now, rather than waiting for the nightly refresh."""

    @extend_schema(
        operation_id="insights_refresh", request=None, responses=InsightSerializer(many=True)
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        cards = services.refresh(self.workspace_context.workspace)
        return Response(InsightSerializer(cards, many=True).data)


class _Change(_Base):
    # Dismissing or snoozing hides a card for everyone in the workspace.
    required_action = Action.SAVE_REPORTS


class InsightDismissView(_Change):
    @extend_schema(operation_id="insights_dismiss", request=None, responses=InsightSerializer)
    def post(self, request: Request, workspace_id: str, insight_id) -> Response:
        card = services.dismiss(self.card(insight_id), request.user)
        return Response(InsightSerializer(card).data)


class InsightSnoozeView(_Change):
    @extend_schema(
        operation_id="insights_snooze", request=SnoozeSerializer, responses=InsightSerializer
    )
    def post(self, request: Request, workspace_id: str, insight_id) -> Response:
        body = SnoozeSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        card = services.snooze(self.card(insight_id), body.validated_data["days"])
        return Response(InsightSerializer(card).data)


class KpiView(_Base):
    @extend_schema(operation_id="kpis_list", responses=KpiSerializer(many=True))
    def get(self, request: Request, workspace_id: str) -> Response:
        return Response(KpiSerializer(kpis(self.workspace_context.workspace), many=True).data)
