from rest_framework import serializers

from .models import ChangeProposal


class ImpactTableSerializer(serializers.Serializer):
    id = serializers.CharField()
    label = serializers.CharField()
    new = serializers.BooleanField()
    before = serializers.ListField(child=serializers.CharField())
    after = serializers.ListField(child=serializers.CharField())


class ImpactExampleSerializer(serializers.Serializer):
    table = serializers.CharField()
    record_id = serializers.CharField()
    record = serializers.CharField()
    field = serializers.CharField()
    before = serializers.CharField()
    after = serializers.CharField()


class ImpactReportSerializer(serializers.Serializer):
    id = serializers.CharField()
    title = serializers.CharField()


class ImpactRecordsSerializer(serializers.Serializer):
    changed = serializers.IntegerField()
    unchanged = serializers.IntegerField()


class ImpactSerializer(serializers.Serializer):
    lines = serializers.ListField(child=serializers.CharField())
    forms = serializers.ListField(child=serializers.CharField())
    reports = ImpactReportSerializer(many=True, help_text="Reports on the tables it touches.")
    records = ImpactRecordsSerializer()
    tables = ImpactTableSerializer(many=True, help_text="Each table's fields before and after.")
    examples = ImpactExampleSerializer(many=True)
    operations = serializers.ListField(
        child=serializers.DictField(), help_text="The raw change operations (technical view)."
    )


class ChangeProposalSerializer(serializers.ModelSerializer):
    impact = ImpactSerializer(read_only=True)
    evidence = serializers.ListField(child=serializers.CharField(), read_only=True)
    can_undo = serializers.SerializerMethodField(help_text="Applied and nothing depends on it.")
    undo_blockers = serializers.SerializerMethodField(
        help_text="Why it can't be undone now, in plain words."
    )
    report_id = serializers.SerializerMethodField(
        help_text="The report an applied report idea saved."
    )

    class Meta:
        model = ChangeProposal
        fields = [
            "id",
            "kind",
            "source",
            "title",
            "explanation",
            "evidence",
            "risk",
            "status",
            "impact",
            "error",
            "later_until",
            "decided_at",
            "applied_at",
            "undone_at",
            "created_at",
            "can_undo",
            "undo_blockers",
            "report_id",
        ]
        read_only_fields = fields

    def get_report_id(self, obj) -> str | None:
        if obj.status != ChangeProposal.Status.APPLIED:
            return None
        reports = (obj.undo or {}).get("reports") or []
        return reports[0] if reports else None

    def _blockers(self, obj) -> list[str]:
        if obj.status != ChangeProposal.Status.APPLIED:
            return []
        cache = self.context.setdefault("_blockers", {})
        if obj.pk not in cache:
            from .engine import blockers

            cache[obj.pk] = blockers(obj)
        return cache[obj.pk]

    def get_can_undo(self, obj) -> bool:
        return obj.status == ChangeProposal.Status.APPLIED and not self._blockers(obj)

    def get_undo_blockers(self, obj) -> list[str]:
        return self._blockers(obj)


class ScanResultSerializer(serializers.Serializer):
    created = serializers.IntegerField(help_text="New suggestions added to the feed.")


class QualityRecordSerializer(serializers.Serializer):
    id = serializers.CharField()
    title = serializers.CharField()


class QualityFindingSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(
        choices=[
            "missing",
            "duplicates",
            "repeated_names",
            "spellings",
            "odd_values",
            "needs_check",
        ]
    )
    text = serializers.CharField()
    count = serializers.IntegerField()
    field_id = serializers.CharField(required=False)
    field = serializers.CharField(required=False)
    filter = serializers.JSONField(required=False, help_text="A record-list filter to see them.")
    records = QualityRecordSerializer(many=True, required=False)
    needs_check = serializers.BooleanField(required=False)
    proposals = serializers.ListField(child=serializers.CharField(), help_text="Suggested fixes.")


class QualityTableSerializer(serializers.Serializer):
    id = serializers.CharField()
    key = serializers.CharField()
    label = serializers.CharField()
    records = serializers.IntegerField()
    checked = serializers.IntegerField(help_text="Records looked at (the first 20,000).")
    findings = QualityFindingSerializer(many=True)


class QualitySerializer(serializers.Serializer):
    tables = QualityTableSerializer(many=True)


class RestructureRequestSerializer(serializers.Serializer):
    operation = serializers.DictField(
        help_text="One restructuring change: rename, retire_field, change_type, move_fields "
        "or split_table (apps/changes/operations.py)."
    )
