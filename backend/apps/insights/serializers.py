from rest_framework import serializers

from .models import Insight


class InsightNumberSerializer(serializers.Serializer):
    value = serializers.JSONField(
        help_text="A decimal string for money, a whole number for counts."
    )
    type = serializers.CharField(help_text="money, count, percent, days or quantity.")
    currency = serializers.CharField(allow_null=True)
    text = serializers.CharField(help_text="How the number reads in the sentence.")


class InsightLinkSerializer(serializers.Serializer):
    table = serializers.CharField(help_text="The table key to open.")
    filter = serializers.JSONField(required=False, help_text='{"all": [...]} table filters.')
    ordering = serializers.CharField(required=False)


class InsightPointSerializer(serializers.Serializer):
    label = serializers.CharField()
    value = serializers.CharField()


class InsightChartSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["line", "bar"])
    type = serializers.CharField()
    currency = serializers.CharField(allow_null=True)
    points = InsightPointSerializer(many=True)


class InsightSerializer(serializers.ModelSerializer):
    numbers = serializers.DictField(child=InsightNumberSerializer())
    link = InsightLinkSerializer(allow_null=True)
    chart = InsightChartSerializer(allow_null=True)

    class Meta:
        model = Insight
        fields = [
            "id",
            "kind",
            "title",
            "sentence",
            "phrased",
            "numbers",
            "headline",
            "query",
            "link",
            "chart",
            "why",
            "updated_at",
        ]
        read_only_fields = fields


class SnoozeSerializer(serializers.Serializer):
    days = serializers.ChoiceField(choices=[1, 7, 30], default=7)


class KpiSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    value = InsightNumberSerializer()
    previous = InsightNumberSerializer(allow_null=True)
    change = serializers.CharField(allow_null=True, help_text="Percent change, one decimal.")
    compared_with = serializers.CharField(allow_null=True)
    link = InsightLinkSerializer(allow_null=True)
