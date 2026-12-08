from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.tenancy.serializers import WorkspaceSerializer

from .models import BusinessProfile, GenerationJob, ReviewItem, SourceFile

BUSINESS_TYPES = [
    "retail_shop",
    "restaurant",
    "pharmacy",
    "fashion",
    "wholesale",
    "services",
    "other",
]
SIZES = ["just_me", "2_5", "6_20", "20_plus"]


class OnboardingStartSerializer(serializers.Serializer):
    business_name = serializers.CharField(max_length=120)
    business_type = serializers.ChoiceField(choices=BUSINESS_TYPES)
    size = serializers.ChoiceField(choices=SIZES, required=False, allow_blank=True)
    currency = serializers.RegexField(r"^[A-Z]{3}$", required=False, default="NGN")


class BusinessProfileSerializer(serializers.ModelSerializer):
    business_name = serializers.CharField(source="workspace.name", read_only=True)
    currency = serializers.CharField(source="workspace.currency", read_only=True)
    consent = serializers.BooleanField(write_only=True, required=False)
    consent_given = serializers.SerializerMethodField()
    business_type = serializers.ChoiceField(choices=BUSINESS_TYPES, required=False)
    size = serializers.ChoiceField(choices=SIZES, required=False, allow_blank=True)
    quick_facts = serializers.ListField(
        child=serializers.CharField(max_length=80), max_length=12, required=False
    )
    description = serializers.CharField(max_length=4000, required=False, allow_blank=True)

    class Meta:
        model = BusinessProfile
        fields = [
            "business_name",
            "currency",
            "business_type",
            "size",
            "description",
            "quick_facts",
            "no_files",
            "step",
            "consent",
            "consent_given",
        ]

    def get_consent_given(self, obj: BusinessProfile) -> bool:
        return obj.consent_at is not None


class OnboardingStartResponseSerializer(serializers.Serializer):
    workspace = WorkspaceSerializer()
    profile = BusinessProfileSerializer()


class ColumnProfileSerializer(serializers.Serializer):
    name = serializers.CharField()
    filled = serializers.IntegerField()
    distinct = serializers.IntegerField()
    samples = serializers.ListField(child=serializers.CharField())


class ProblemSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()


class SheetProfileSerializer(serializers.Serializer):
    name = serializers.CharField()
    header_row = serializers.IntegerField()
    row_count = serializers.IntegerField()
    column_count = serializers.IntegerField()
    columns = ColumnProfileSerializer(many=True)
    preview = serializers.ListField(child=serializers.ListField(child=serializers.CharField()))
    problems = ProblemSerializer(many=True)
    included = serializers.BooleanField()


class SourceFileSerializer(serializers.ModelSerializer):
    sheets = serializers.SerializerMethodField()

    class Meta:
        model = SourceFile
        fields = ["id", "name", "kind", "size", "status", "error", "sheets", "created_at"]

    @extend_schema_field(SheetProfileSerializer(many=True))
    def get_sheets(self, obj: SourceFile) -> list[dict]:
        excluded = set(obj.excluded_sheets)
        return SheetProfileSerializer(
            [{**s, "included": s["name"] not in excluded} for s in obj.profile], many=True
        ).data


class SourceFileUpdateSerializer(serializers.Serializer):
    excluded_sheets = serializers.ListField(child=serializers.CharField(), max_length=100)


class UploadSerializer(serializers.Serializer):
    file = serializers.FileField()


class StageSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    state = serializers.ChoiceField(choices=["waiting", "running", "done", "failed"])
    message = serializers.CharField()


class ActivationReportSerializer(serializers.Serializer):
    tables = serializers.DictField(
        child=serializers.IntegerField(), help_text="Records imported per table ID."
    )
    flagged = serializers.IntegerField(help_text="Records imported with a Needs check flag.")


class GenerationJobSerializer(serializers.ModelSerializer):
    stages = serializers.SerializerMethodField()
    must_decide = serializers.SerializerMethodField()
    activation_report = serializers.SerializerMethodField()

    class Meta:
        model = GenerationJob
        fields = [
            "id",
            "status",
            "stage",
            "stages",
            "error_stage",
            "error_code",
            "error_message",
            "summary",
            "rows_read",
            "rows_matched",
            "must_decide",
            "activation_status",
            "activation_error",
            "activation_report",
            "activated_at",
            "created_at",
            "finished_at",
        ]

    @extend_schema_field(ActivationReportSerializer(allow_null=True))
    def get_activation_report(self, obj: GenerationJob) -> dict | None:
        report = obj.activation_report or {}
        if not report:
            return None
        return {"tables": report.get("tables", {}), "flagged": report.get("flagged", 0)}

    @extend_schema_field(StageSerializer(many=True))
    def get_stages(self, obj: GenerationJob) -> list[dict[str, str]]:
        order = [s.value for s in GenerationJob.Stage]
        current = order.index(obj.stage)
        result = []
        for i, stage in enumerate(GenerationJob.Stage):
            if obj.status == GenerationJob.Status.READY or i < current:
                state = "done"
            elif i == current:
                state = (
                    "failed"
                    if obj.status in (GenerationJob.Status.FAILED, GenerationJob.Status.NEEDS_INFO)
                    else "running"
                    if obj.status == GenerationJob.Status.RUNNING
                    else "waiting"
                )
            else:
                state = "waiting"
            result.append(
                {
                    "key": stage.value,
                    "label": stage.label,
                    "state": state,
                    "message": obj.stage_messages.get(stage.value, ""),
                }
            )
        return result

    def get_must_decide(self, obj: GenerationJob) -> int:
        if obj.status != GenerationJob.Status.READY:
            return 0
        return obj.review_items.filter(
            current=True, status=ReviewItem.Status.OPEN, severity=ReviewItem.Severity.MUST_DECIDE
        ).count()


class ReviewItemSerializer(serializers.ModelSerializer):
    choices = serializers.ListField(child=serializers.CharField())
    payload = serializers.DictField()
    resolution = serializers.DictField(allow_null=True)

    class Meta:
        model = ReviewItem
        fields = [
            "id",
            "kind",
            "severity",
            "group_key",
            "message",
            "table_id",
            "field_id",
            "source_file",
            "source_sheet",
            "source_row",
            "choices",
            "payload",
            "undoable",
            "status",
            "resolution",
        ]


class DecisionSerializer(serializers.Serializer):
    item = serializers.UUIDField(required=False)
    group = serializers.DictField(child=serializers.CharField(allow_blank=True), required=False)
    choice = serializers.CharField(max_length=32)
    value = serializers.CharField(max_length=500, required=False, allow_blank=True)
    option = serializers.CharField(max_length=63, required=False)

    def validate(self, attrs):
        if ("item" in attrs) == ("group" in attrs):
            raise serializers.ValidationError("Give either an item or a group.")
        return attrs


class ResolveSerializer(serializers.Serializer):
    decisions = DecisionSerializer(many=True, min_length=1, max_length=1000)


class StructureOperationSerializer(serializers.Serializer):
    op = serializers.ChoiceField(
        choices=[
            "rename_table",
            "rename_field",
            "change_type",
            "set_required",
            "set_options",
            "reject_link",
        ]
    )
    table_id = serializers.CharField(required=False)
    field_id = serializers.CharField(required=False)
    relationship_id = serializers.CharField(required=False)
    label = serializers.CharField(max_length=120, required=False)
    type = serializers.CharField(max_length=16, required=False)
    required = serializers.BooleanField(required=False)
    options = serializers.ListField(child=serializers.CharField(max_length=120), required=False)


class StructureSerializer(serializers.Serializer):
    operations = StructureOperationSerializer(many=True, min_length=1, max_length=100)


class ReviewGroupSerializer(serializers.Serializer):
    kind = serializers.CharField()
    group_key = serializers.CharField()
    title = serializers.CharField()
    severity = serializers.CharField()
    open = serializers.IntegerField()
    total = serializers.IntegerField()
    choices = serializers.ListField(child=serializers.CharField())
    items = ReviewItemSerializer(many=True)


class ReviewFieldSerializer(serializers.Serializer):
    id = serializers.CharField()
    key = serializers.CharField()
    label = serializers.CharField()
    type = serializers.CharField(help_text="The logical type, or 'money' for a currency amount.")
    logical_type = serializers.CharField()
    required = serializers.BooleanField()
    unique = serializers.BooleanField()
    display_role = serializers.CharField(allow_null=True)
    options = serializers.ListField(child=serializers.CharField())
    source_column = serializers.CharField(allow_null=True)


class ReviewTableSerializer(serializers.Serializer):
    id = serializers.CharField()
    key = serializers.CharField()
    label = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    icon = serializers.CharField(allow_null=True)
    records = serializers.IntegerField()
    sentence = serializers.CharField()
    fields = ReviewFieldSerializer(many=True)


class ReviewRelationshipSerializer(serializers.Serializer):
    id = serializers.CharField()
    from_table = serializers.CharField()
    from_field = serializers.CharField()
    to_table = serializers.CharField()
    from_label = serializers.CharField()
    to_label = serializers.CharField()
    field_label = serializers.CharField()
    sentence = serializers.CharField()
    cardinality = serializers.CharField()
    optional = serializers.BooleanField()
    on_delete = serializers.CharField()


class ReconciliationSerializer(serializers.Serializer):
    """A count check (rows in the file vs records) or a money total check."""

    kind = serializers.ChoiceField(choices=["count", "total"])
    table_id = serializers.CharField()
    label = serializers.CharField()
    file = serializers.CharField()
    sheet = serializers.CharField()
    matches = serializers.BooleanField()
    source = serializers.JSONField(help_text="Rows in the file, or the file's total (string).")
    imported = serializers.JSONField(help_text="Records, or the imported total (string).")
    skipped_by_owner = serializers.IntegerField(required=False)
    field_id = serializers.CharField(required=False)
    currency = serializers.CharField(required=False)
    difference = serializers.CharField(required=False)
    corrected_by_owner = serializers.IntegerField(required=False)
    accepted = serializers.BooleanField(required=False)
    file_total = serializers.CharField(required=False)
    file_total_row = serializers.IntegerField(required=False)
    file_total_matches = serializers.BooleanField(required=False)


class ReviewSerializer(serializers.Serializer):
    job = GenerationJobSerializer()
    summary = serializers.CharField()
    tables = ReviewTableSerializer(many=True)
    relationships = ReviewRelationshipSerializer(many=True)
    reconciliation = ReconciliationSerializer(many=True)
    groups = ReviewGroupSerializer(many=True)
    assumptions = ReviewItemSerializer(many=True)
    must_decide = serializers.IntegerField()
    can_activate = serializers.BooleanField()
    cost_usd = serializers.DecimalField(max_digits=12, decimal_places=6)
