"""Onboarding, uploads, generation jobs and review items (spec sections 7, 16 and 17)."""

import uuid

from django.conf import settings
from django.db import models

from apps.tenancy.models import Workspace


class BusinessProfile(models.Model):
    """What the owner told us in onboarding steps 2 and 3, and where they got to."""

    class Step(models.TextChoices):
        BUSINESS = "business", "Your business"
        DESCRIBE = "describe", "Describe it"
        RECORDS = "records", "Add your records"
        REVIEW = "review", "Review and start"
        GENERATING = "generating", "Building"
        DONE = "done", "Done"

    workspace = models.OneToOneField(
        Workspace, on_delete=models.CASCADE, related_name="business_profile"
    )
    business_type = models.CharField(max_length=40, blank=True)
    size = models.CharField(max_length=20, blank=True)
    description = models.TextField(blank=True, max_length=4000)
    quick_facts = models.JSONField(default=list, blank=True)
    no_files = models.BooleanField(default=False)
    step = models.CharField(max_length=16, choices=Step.choices, default=Step.DESCRIBE)
    # Consent to send column profiles and sample rows to the AI provider (NDPA 2023).
    consent_at = models.DateTimeField(null=True, blank=True)
    consent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Profile of {self.workspace}"


class SourceFile(models.Model):
    """An uploaded CSV or XLSX file. The original is kept in private storage for provenance."""

    class Status(models.TextChoices):
        READY = "ready", "Ready"
        UNREADABLE = "unreadable", "Unreadable"

    class Purpose(models.TextChoices):
        ONBOARDING = "onboarding", "Onboarding"  # read by generation, imported at activation
        IMPORT = "import", "Import"  # added later from the Imports screen

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="source_files")
    purpose = models.CharField(max_length=12, choices=Purpose.choices, default=Purpose.ONBOARDING)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=8)  # "csv" | "xlsx"
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    storage_key = models.CharField(max_length=500)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.READY)
    error = models.CharField(max_length=300, blank=True)
    # Sheets with profiles: [{name, header_row, row_count, columns, preview, problems, ...}]
    profile = models.JSONField(default=list, blank=True)
    excluded_sheets = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "sha256"], name="source_file_unique_content"
            )
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def included_sheets(self) -> list[str]:
        return [s["name"] for s in self.profile if s["name"] not in self.excluded_sheets]


class ActivationStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Importing"
    DONE = "done", "Done"
    FAILED = "failed", "Failed"


class GenerationJob(models.Model):
    """One run of the generation pipeline for a workspace (spec section 7, 17)."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        READY = "ready", "Ready for review"
        NEEDS_INFO = "needs_info", "Needs more information"
        FAILED = "failed", "Failed"

    class Stage(models.TextChoices):
        READING = "reading", "Reading your files"
        UNDERSTANDING = "understanding", "Understanding your business"
        CHECKING = "checking", "Checking the design"
        MATCHING = "matching", "Matching your records"
        READY = "ready", "Ready for your review"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="generation_jobs"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    stage = models.CharField(max_length=16, choices=Stage.choices, default=Stage.READING)
    # Per stage: {"reading": "Read 1,240 rows from 3 files", ...}
    stage_messages = models.JSONField(default=dict, blank=True)
    error_stage = models.CharField(max_length=16, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    error_message = models.CharField(max_length=500, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    source_files = models.ManyToManyField(SourceFile, related_name="+", blank=True)

    summary = models.CharField(max_length=500, blank=True)
    proposal = models.JSONField(default=dict, blank=True)
    qa_report = models.JSONField(default=dict, blank=True)
    plan = models.JSONField(default=dict, blank=True)
    # Design flags, QA flags and assumptions from the proposal; mapping items are re-made on
    # every re-run, these aren't.
    base_items = models.JSONField(default=list, blank=True)
    reconciliation = models.JSONField(default=list, blank=True)
    table_counts = models.JSONField(default=dict, blank=True)
    rows_read = models.PositiveIntegerField(default=0)
    rows_matched = models.PositiveIntegerField(default=0)
    draft = models.ForeignKey(
        "schema_registry.SchemaVersion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    # Activation: importing the reviewed records and publishing the design (Phase 5).
    activation_status = models.CharField(
        max_length=16, choices=ActivationStatus.choices, blank=True, default=""
    )
    activation_error = models.CharField(max_length=500, blank=True)
    # {"tables": {table_id: count}, "flagged": n, "totals": [...]} after a successful import.
    activation_report = models.JSONField(default=dict, blank=True)
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    activated_at = models.DateTimeField(null=True, blank=True)

    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # At most one job per workspace is in flight, so double clicks can't start two.
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(status__in=["queued", "running"]),
                name="generation_job_one_active",
            )
        ]

    def __str__(self) -> str:
        return f"Generation {self.id} ({self.status})"

    @property
    def is_active(self) -> bool:
        return self.status in (self.Status.QUEUED, self.Status.RUNNING)


class ReviewItem(models.Model):
    """One uncertainty awaiting the owner, or one assumption they can undo (ADR-17)."""

    class Severity(models.TextChoices):
        MUST_DECIDE = "must_decide", "Must decide"
        ASSUMED = "assumed", "Assumed"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        RESOLVED = "resolved", "Resolved"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="review_items")
    job = models.ForeignKey(GenerationJob, on_delete=models.CASCADE, related_name="review_items")
    fingerprint = models.CharField(max_length=300)
    kind = models.CharField(max_length=40)
    severity = models.CharField(max_length=16, choices=Severity.choices)
    group_key = models.CharField(max_length=120, blank=True)
    message = models.CharField(max_length=500)
    table_id = models.CharField(max_length=60, blank=True)
    field_id = models.CharField(max_length=60, blank=True)
    source_file = models.CharField(max_length=255, blank=True)
    source_sheet = models.CharField(max_length=255, blank=True)
    source_row = models.PositiveIntegerField(null=True, blank=True)
    choices = models.JSONField(default=list, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    undoable = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    resolution = models.JSONField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    # False once a re-run no longer produces this item (the problem went away).
    current = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["severity", "kind", "source_row", "created_at"]
        constraints = [
            models.UniqueConstraint(fields=["job", "fingerprint"], name="review_item_unique_fp")
        ]
        indexes = [models.Index(fields=["job", "current", "status"], name="review_item_job_open")]

    def __str__(self) -> str:
        return f"{self.kind}: {self.message[:60]}"


class DataImport(models.Model):
    """Rows from a file added after activation, brought into one existing table (spec s.15
    "Imports": upload history, add more files, job status). The same mapping code as
    activation reads the rows; the owner's decisions are kept by fingerprint."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Importing"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="imports")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    source_file = models.ForeignKey(
        SourceFile, on_delete=models.SET_NULL, null=True, blank=True, related_name="imports"
    )
    file_name = models.CharField(max_length=255)
    sheet = models.CharField(max_length=255, blank=True)
    table_id = models.CharField(max_length=60, blank=True)
    # {source column header: field ID}; a column left out isn't imported.
    columns = models.JSONField(default=dict, blank=True)
    # {fingerprint: {"choice": ..., "value"?: ..., "option"?: ...}}
    decisions = models.JSONField(default=dict, blank=True)
    # The latest mapping run: items to check, counts and a preview of the first rows.
    items = models.JSONField(default=list, blank=True)
    counts = models.JSONField(default=dict, blank=True)
    preview = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    error = models.CharField(max_length=500, blank=True)
    # After the import: {"tables": {table_id: n}, "flagged": n, "skipped": n, "problems": [...]}
    report = models.JSONField(default=dict, blank=True)
    imported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Import of {self.file_name} ({self.status})"


# For the OpenAPI enum name (config/settings.py ENUM_NAME_OVERRIDES).
IMPORT_STATUSES = DataImport.Status
REVIEW_ITEM_STATUSES = ReviewItem.Status
