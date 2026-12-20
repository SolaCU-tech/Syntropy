from rest_framework import serializers

from apps.query.serializers import QueryResultSerializer

from .models import Report
from .services import PERIODS


class ReportSerializer(serializers.ModelSerializer):
    query = serializers.JSONField(help_text="The query AST (see the query endpoint).")
    date_field = serializers.JSONField(
        allow_null=True,
        required=False,
        help_text='{"field": "fld_x", "via": [...]}: the date the date range applies to.',
    )
    default_period = serializers.ChoiceField(choices=PERIODS, required=False)

    class Meta:
        model = Report
        fields = [
            "id",
            "title",
            "description",
            "query",
            "date_field",
            "default_period",
            "chart",
            "starter_key",
            "pinned",
            "schema_version",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "starter_key",
            "schema_version",
            "created_by",
            "created_at",
            "updated_at",
        ]


class RunRequestSerializer(serializers.Serializer):
    period = serializers.ChoiceField(choices=PERIODS, required=False)
    start = serializers.DateField(required=False, help_text="For period=custom.")
    end = serializers.DateField(required=False, help_text="For period=custom, inclusive.")
    compare = serializers.BooleanField(default=False, help_text="Also total the period before.")


class PeriodSerializer(serializers.Serializer):
    name = serializers.CharField()
    start = serializers.DateField(allow_null=True)
    end = serializers.DateField(allow_null=True, help_text="Inclusive.")


class ReportRunSerializer(serializers.Serializer):
    report = ReportSerializer()
    period = PeriodSerializer()
    previous_period = PeriodSerializer(allow_null=True)
    result = QueryResultSerializer()
    totals = QueryResultSerializer(
        allow_null=True, help_text="The measures over the whole period (the KPI row)."
    )
    previous_totals = QueryResultSerializer(allow_null=True)
