from rest_framework import serializers

from .models import LedgerPage


class LedgerUploadSerializer(serializers.Serializer):
    image = serializers.FileField(help_text="A photo of one ledger page (JPEG, PNG or WebP).")
    table = serializers.CharField(
        required=False, allow_blank=True, help_text="The table the rows are for, if known."
    )


class LedgerPageSerializer(serializers.ModelSerializer):
    reading = serializers.JSONField(
        read_only=True,
        allow_null=True,
        help_text="Columns, rows of cells (text, value, box, flags) and written totals.",
    )

    class Meta:
        model = LedgerPage
        fields = [
            "id",
            "name",
            "status",
            "error",
            "table_id",
            "width",
            "height",
            "reading",
            "saved_count",
            "saved_at",
            "created_at",
        ]
        read_only_fields = fields
