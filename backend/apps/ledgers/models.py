"""Photos of handwritten ledger pages and what was read from them (Phase 7, spec section 7
"Handwriting", FR-18).

The photo is kept (straightened and resized, as the AI saw it) so every value can be shown
beside the spot it was read from. Nothing read from a page becomes a record until a person
has checked the page and saved it (step 4).
"""

import uuid

from django.conf import settings
from django.db import models

from apps.tenancy.models import Workspace


class LedgerPage(models.Model):
    class Status(models.TextChoices):
        READING = "reading", "Being read"
        READY = "ready", "Ready to check"
        FAILED = "failed", "Couldn't be read"
        SAVED = "saved", "Sent to import"  # or, during setup, added to the setup's files

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="ledger_pages")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    name = models.CharField(max_length=255)
    # The photo as the AI saw it: upright, at most LEDGER_IMAGE_MAX_SIDE pixels, JPEG.
    storage_key = models.CharField(max_length=500)
    sha256 = models.CharField(max_length=64)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    # Photos added together: reviewed together and, where their columns match, saved as one
    # file or import. Pages from before batches have none and are checked one by one.
    batch = models.UUIDField(null=True, blank=True, db_index=True)
    # The table the rows are for, when the person chose one; else the AI suggests one.
    table_id = models.CharField(max_length=52, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.READING)
    error = models.CharField(max_length=300, blank=True)
    # What was read: columns, rows of cells with their spots on the photo and flags, and
    # the totals written on the page (apps/ledgers/reading.py).
    reading = models.JSONField(null=True, blank=True)
    # The import a checked page became (step 4): its rows go in like a spreadsheet's.
    data_import = models.ForeignKey(
        "ingestion.DataImport", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # The setup file a checked page became when it was added before there were tables.
    source_file = models.ForeignKey(
        "ingestion.SourceFile", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    saved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ledger_pages"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["workspace", "sha256"], name="ledger_page_unique_photo")
        ]

    def __str__(self) -> str:
        return self.name
