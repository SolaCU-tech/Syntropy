"""AI usage for Settings (spec section 15): this month's generation and Ask use."""

from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Count, Sum
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response

from apps.query.engine import workspace_today
from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from .client import workspace_spend
from .models import AIUsage

LABELS = {
    "proposal": "Designing your tables",
    "qa": "Checking the design",
    "codes": "Reading short codes",
    "ask": "Ask",
    "insight_phrasing": "Insight wording",
    "anomaly_review": "Unusual days",
    "ledger_read": "Reading ledger pages",
    "ledger_check": "Second reading of ledger pages",
}


class UsageLineSerializer(serializers.Serializer):
    purpose = serializers.CharField()
    label = serializers.CharField()
    calls = serializers.IntegerField()
    cost_usd = serializers.DecimalField(max_digits=12, decimal_places=4)


class AIUsageSerializer(serializers.Serializer):
    month = serializers.CharField(help_text="YYYY-MM, in the workspace's time zone.")
    this_month = UsageLineSerializer(many=True)
    month_cost_usd = serializers.DecimalField(max_digits=12, decimal_places=4)
    total_cost_usd = serializers.DecimalField(max_digits=12, decimal_places=4)
    budget_usd = serializers.DecimalField(max_digits=12, decimal_places=2)
    ask_today = serializers.IntegerField()
    ask_per_day = serializers.IntegerField()
    builds_today = serializers.IntegerField()
    builds_per_day = serializers.IntegerField()


class AIUsageView(WorkspaceScopedAPIView):
    required_action = Action.MANAGE_MEMBERS

    @extend_schema(operation_id="ai_usage", responses=AIUsageSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        from apps.ingestion.models import GenerationJob
        from apps.query.views import asked_today

        workspace = self.workspace_context.workspace
        today = workspace_today(workspace)
        zone = ZoneInfo(workspace.timezone)
        month_start = datetime.combine(today.replace(day=1), time.min, zone)
        day_start = datetime.combine(today, time.min, zone)
        rows = (
            AIUsage.objects.filter(workspace=workspace, created_at__gte=month_start)
            .values("purpose")
            .annotate(calls=Count("id"), cost=Sum("cost_usd"))
            .order_by("purpose")
        )
        lines = [
            {
                "purpose": r["purpose"],
                "label": LABELS.get(r["purpose"], r["purpose"]),
                "calls": r["calls"],
                "cost_usd": r["cost"] or Decimal(0),
            }
            for r in rows
        ]
        body = {
            "month": f"{today:%Y-%m}",
            "this_month": lines,
            "month_cost_usd": sum((line["cost_usd"] for line in lines), Decimal(0)),
            "total_cost_usd": workspace_spend(workspace),
            "budget_usd": Decimal(str(settings.AI_WORKSPACE_BUDGET_USD)),
            "ask_today": asked_today(workspace),
            "ask_per_day": settings.ASK_QUESTIONS_PER_DAY,
            "builds_today": GenerationJob.objects.filter(
                workspace=workspace, created_at__gte=day_start
            ).count(),
            "builds_per_day": settings.GENERATION_JOBS_PER_DAY,
        }
        return Response(AIUsageSerializer(body).data)
