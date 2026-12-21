from rest_framework import serializers

from apps.query.serializers import QueryResultSerializer

from .models import Dashboard, Report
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


class MarginsSerializer(serializers.Serializer):
    rows = QueryResultSerializer(help_text="Grouped by the first grouping only.")
    columns = QueryResultSerializer(help_text="Grouped by the second grouping only.")


class ReportRunSerializer(serializers.Serializer):
    report = ReportSerializer()
    period = PeriodSerializer()
    previous_period = PeriodSerializer(allow_null=True)
    result = QueryResultSerializer()
    totals = QueryResultSerializer(
        allow_null=True, help_text="The measures over the whole period (the KPI row)."
    )
    previous_totals = QueryResultSerializer(allow_null=True)
    margins = MarginsSerializer(
        allow_null=True,
        required=False,
        help_text="For a cross-table: the measures by each grouping alone (row and column "
        "totals), worked out by the database so averages and worked-out measures are right.",
    )


GRID_COLUMNS = 12
MAX_TILES = 24


class TileSerializer(serializers.Serializer):
    report = serializers.UUIDField()
    x = serializers.IntegerField(min_value=0, max_value=GRID_COLUMNS - 1)
    y = serializers.IntegerField(min_value=0, max_value=1000)
    w = serializers.IntegerField(min_value=2, max_value=GRID_COLUMNS)
    h = serializers.IntegerField(min_value=2, max_value=12)

    def validate(self, attrs):
        if attrs["x"] + attrs["w"] > GRID_COLUMNS:
            raise serializers.ValidationError("A tile can't go past the right edge.")
        return attrs


class DashboardSerializer(serializers.ModelSerializer):
    period = serializers.ChoiceField(choices=[p for p in PERIODS if p != "custom"], required=False)
    tiles = TileSerializer(many=True, required=False)

    class Meta:
        model = Dashboard
        fields = [
            "id",
            "title",
            "description",
            "period",
            "tiles",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def validate_tiles(self, tiles):
        if len(tiles) > MAX_TILES:
            raise serializers.ValidationError(f"A dashboard holds at most {MAX_TILES} reports.")
        workspace = self.context["workspace"]
        ids = {str(t["report"]) for t in tiles}
        found = {
            str(i)
            for i in Report.objects.filter(workspace=workspace, id__in=ids).values_list(
                "id", flat=True
            )
        }
        if ids - found:
            raise serializers.ValidationError("A report on this dashboard doesn't exist.")
        return [{**t, "report": str(t["report"])} for t in tiles]


class ReportScheduleSerializer(serializers.Serializer):
    frequency = serializers.ChoiceField(
        choices=["daily", "weekly", "monthly"],
        allow_null=True,
        help_text="daily (each morning, for yesterday), weekly (Mondays, for last week), "
        "monthly (the 1st, for last month), or null for no email.",
    )
