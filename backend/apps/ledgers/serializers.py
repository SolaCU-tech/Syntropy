from rest_framework import serializers

from .models import LedgerPage


class LedgerUploadSerializer(serializers.Serializer):
    image = serializers.FileField(help_text="A photo of one ledger page (JPEG, PNG or WebP).")
    table = serializers.CharField(
        required=False, allow_blank=True, help_text="The table the rows are for, if known."
    )
    batch = serializers.UUIDField(
        required=False, help_text="Photos added together share one: they're reviewed together."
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

    for_setup = serializers.SerializerMethodField(
        help_text="Added before the workspace has tables: the checked page becomes a setup file."
    )

    def get_for_setup(self, page) -> bool:
        if "for_setup" in self.context:  # worked out once for a list
            return self.context["for_setup"]
        from .services import for_setup

        return for_setup(page)

    class Meta:
        model = LedgerPage
        fields = [
            "id",
            "name",
            "status",
            "error",
            "table_id",
            "batch",
            "width",
            "height",
            "reading",
            "data_import",
            "source_file",
            "for_setup",
            "saved_at",
            "created_at",
        ]
        read_only_fields = fields


class BatchCellEditSerializer(serializers.Serializer):
    page = serializers.UUIDField()
    row = serializers.IntegerField(min_value=0)
    column = serializers.CharField(max_length=10)
    value = serializers.CharField(allow_blank=True, allow_null=True, max_length=500)


class BatchRowSerializer(serializers.Serializer):
    page = serializers.UUIDField()
    row = serializers.IntegerField(min_value=0)


class BatchEditSerializer(serializers.Serializer):
    cells = BatchCellEditSerializer(
        many=True, required=False, help_text="Correct a cell, or send its value to confirm it."
    )
    keep_rows = BatchRowSerializer(
        many=True, required=False, help_text="Keep a row only one reading saw."
    )
    remove_rows = BatchRowSerializer(many=True, required=False)
    table = serializers.CharField(required=False, allow_blank=True)
    columns = serializers.DictField(
        child=serializers.CharField(allow_blank=True),
        required=False,
        help_text="Column heading to the field it fills on every page (blank: none).",
    )


class BatchItemSerializer(serializers.Serializer):
    page = serializers.UUIDField()
    page_name = serializers.CharField()
    row = serializers.IntegerField()
    column = serializers.CharField(allow_null=True, help_text="None: the whole row is in doubt.")
    heading = serializers.CharField(allow_blank=True)
    kind = serializers.CharField()
    text = serializers.CharField(allow_blank=True)
    value = serializers.CharField(allow_null=True)
    second = serializers.CharField(allow_null=True)
    flags = serializers.ListField(child=serializers.CharField())
    notes = serializers.ListField(child=serializers.CharField())
    box = serializers.ListField(child=serializers.IntegerField(), allow_null=True)
    cells = serializers.JSONField(help_text="For a row in doubt: heading to text, as read.")


class BatchPageSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    status = serializers.CharField()
    error = serializers.CharField(allow_blank=True)
    width = serializers.IntegerField()
    height = serializers.IntegerField()
    rows = serializers.IntegerField()
    flagged = serializers.IntegerField()


class BatchColumnSerializer(serializers.Serializer):
    heading = serializers.CharField()
    field = serializers.CharField(allow_null=True)
    kind = serializers.CharField()


class BatchSerializer(serializers.Serializer):
    batch = serializers.UUIDField()
    for_setup = serializers.BooleanField()
    pages = BatchPageSerializer(many=True)
    reading = serializers.IntegerField(help_text="Pages still being read.")
    flagged = serializers.IntegerField(help_text="Flagged cells and rows still to look at.")
    items = BatchItemSerializer(many=True, help_text="Only what was flagged, page by page.")
    table = serializers.CharField(allow_null=True)
    columns = BatchColumnSerializer(many=True)
    ready = serializers.BooleanField(help_text="Every page read and nothing left to look at.")
    saved = serializers.BooleanField(help_text="Already sent on to the data review.")
    source_files = serializers.ListField(child=serializers.UUIDField())
    imports = serializers.ListField(child=serializers.UUIDField())
