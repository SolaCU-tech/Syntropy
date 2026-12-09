"""Storing and reading uploaded files (spec section 16 step 4, section 20 uploads).

Originals go to private object storage under the workspace's prefix and are only ever read
back by the backend. Type and size are checked before anything is stored; each file is
parsed and profiled straight away so the onboarding card can show its sheets, counts, a
five-row preview and any obvious problems.
"""

import hashlib
import re
import uuid

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from .models import SourceFile
from .parsing import UnreadableFile, file_kind, read_file
from .pipeline import SourceInput
from .profiling import profile_sheet, split_sheet


def upload_storage():
    return storages["uploads"]


def _safe_name(name: str) -> str:
    base = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .") or "upload"
    return cleaned[:120]


def store_upload(
    workspace, user, uploaded, *, purpose: str = SourceFile.Purpose.ONBOARDING
) -> SourceFile:
    """Validate, profile and store one uploaded file; return its SourceFile row."""
    name = (uploaded.name or "upload")[:255]
    kind = file_kind(name)
    if kind is None:
        raise ValidationError({"file": ["Only CSV and Excel (.xlsx) files are supported."]})
    if uploaded.size > settings.UPLOAD_MAX_BYTES:
        limit = settings.UPLOAD_MAX_BYTES // (1024 * 1024)
        raise ValidationError({"file": [f"This file is too large. The limit is {limit} MB."]})
    limit = (
        settings.IMPORT_MAX_FILES
        if purpose == SourceFile.Purpose.IMPORT
        else settings.UPLOAD_MAX_FILES
    )
    if SourceFile.objects.filter(workspace=workspace, purpose=purpose).count() >= limit:
        raise ValidationError({"file": [f"You can add up to {limit} files."]})
    data = uploaded.read()
    digest = hashlib.sha256(data).hexdigest()
    existing = SourceFile.objects.filter(workspace=workspace, sha256=digest).first()
    if existing is not None:
        raise ValidationError({"file": [f"You've already added this file ({existing.name})."]})

    profile: list[dict] = []
    status, error = SourceFile.Status.READY, ""
    try:
        sheets = [split_sheet(s) for s in read_file(name, data)]
        profile = [profile_sheet(s) for s in sheets]
    except UnreadableFile as exc:
        status, error = SourceFile.Status.UNREADABLE, str(exc)

    key = ""
    if status == SourceFile.Status.READY:
        key = upload_storage().save(
            f"workspaces/{workspace.id}/uploads/{uuid.uuid4().hex}/{_safe_name(name)}",
            ContentFile(data),
        )
    try:
        with transaction.atomic():
            return SourceFile.objects.create(
                workspace=workspace,
                uploaded_by=user,
                purpose=purpose,
                name=name,
                kind=kind,
                size=len(data),
                sha256=digest,
                storage_key=key,
                status=status,
                error=error,
                profile=profile,
                # Empty sheets start excluded; the owner can switch them on.
                excluded_sheets=[s["name"] for s in profile if not s["row_count"]],
            )
    except IntegrityError:
        if key:
            upload_storage().delete(key)
        raise ValidationError({"file": ["You've already added this file."]}) from None


def delete_upload(source: SourceFile) -> None:
    key = source.storage_key
    source.delete()
    if key:
        transaction.on_commit(lambda: upload_storage().delete(key))


def load_source(source: SourceFile) -> SourceInput:
    """Read a stored file back and split its included sheets (for generation and mapping)."""
    with upload_storage().open(source.storage_key, "rb") as handle:
        data = handle.read()
    sheets = [split_sheet(s) for s in read_file(source.name, data)]
    included = set(source.included_sheets)
    return SourceInput(file=source.name, sheets=[s for s in sheets if s.name in included])
