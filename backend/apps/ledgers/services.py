"""Adding a ledger page and reading it."""

from __future__ import annotations

import logging
import uuid

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.ai.providers import ProviderError
from apps.storage.errors import StorageError
from apps.storage.schema import active_schema

from . import images
from .models import LedgerPage

logger = logging.getLogger("syntropy.ledgers")


def add_page(workspace, user, uploaded, *, table_id: str = "", can_see=None) -> LedgerPage:
    """Store a photo of a ledger page and queue its reading."""
    try:
        ssd = active_schema(workspace).ssd
    except StorageError:
        raise ValidationError(
            {"image": ["Set up the workspace before adding ledger pages."]}
        ) from None
    if table_id:
        table = ssd.table_by_id(table_id)
        if table is None or (can_see is not None and not can_see(table_id)):
            raise ValidationError({"table": ["Choose one of your tables."]})
    photo = images.prepare(uploaded.read())
    existing = LedgerPage.objects.filter(workspace=workspace, sha256=photo.sha256).first()
    if existing is not None:
        raise ValidationError({"image": [f"You've already added this photo ({existing.name})."]})
    page_id = uuid.uuid4()
    key = images.store(workspace, page_id, photo)
    page = LedgerPage.objects.create(
        id=page_id,
        workspace=workspace,
        uploaded_by=user,
        name=(uploaded.name or "Ledger page")[:255],
        storage_key=key,
        sha256=photo.sha256,
        width=photo.width,
        height=photo.height,
        table_id=table_id,
    )
    from .tasks import read_ledger_page

    transaction.on_commit(lambda: read_ledger_page.delay(str(workspace.id), str(page.id)))
    return page


def read(page: LedgerPage) -> LedgerPage:
    from .reading import read_page

    try:
        page.reading = read_page(page)
        page.status = LedgerPage.Status.READY
        page.error = ""
    except ProviderError as exc:
        logger.warning("Ledger page not read", extra={"error_code": exc.code})
        page.status = LedgerPage.Status.FAILED
        page.error = str(exc)[:300]
    page.save(update_fields=["reading", "status", "error", "updated_at"])
    return page
