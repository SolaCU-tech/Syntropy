from rest_framework import serializers

from .models import LedgerPage


class LedgerUploadSerializer(serializers.Serializer):
    image = serializers.FileField(help_text="A photo of one ledger page (JPEG, PNG or WebP).")
    table = serializers.CharField(
        required=False, allow_blank=True, help_text="The table the rows are for, if known."
    )


class CellEditSerializer(serializers.Serializer):
    row = serializers.IntegerField(min_value=0)
    column = serializers.CharField(max_length=10)
    value = serializers.CharField(allow_blank=True, allow_null=True, max_length=500)


class LedgerEditSerializer(serializers.Serializer):
    cells = CellEditSerializer(
        many=True,
        required=False,
        help_text="Set a cell's value. Sending the value it already has confirms it as read.",
    )
    remove_rows = serializers.ListField(child=serializers.IntegerField(min_value=0), required=False)
    add_row = serializers.BooleanField(required=False, help_text="Add an empty row at the end.")
    table = serializers.CharField(required=False, allow_blank=True)
    columns = serializers.DictField(
        child=serializers.CharField(allow_blank=True),
        required=False,
        help_text="Column key to the field it fills (blank: none).",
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
            "data_import",
            "saved_at",
            "created_at",
        ]
        read_only_fields = fields
