"""Checking, straightening and storing ledger photos."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass

from django.conf import settings
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework.exceptions import ValidationError

ACCEPTED = {"JPEG", "PNG", "WEBP", "MPO"}  # MPO: some phone cameras' JPEGs


@dataclass
class Photo:
    data: bytes  # JPEG
    width: int
    height: int
    sha256: str


def prepare(raw: bytes) -> Photo:
    """Upright (from the camera's orientation tag), at most LEDGER_IMAGE_MAX_SIDE pixels on
    its longest side, as JPEG. This is the picture the AI reads and the person checks
    against, so the spots the AI gives match what is shown."""
    if len(raw) > settings.LEDGER_UPLOAD_MAX_BYTES:
        limit = settings.LEDGER_UPLOAD_MAX_BYTES // (1024 * 1024)
        raise ValidationError({"image": [f"This photo is too large. The limit is {limit} MB."]})
    try:
        image = Image.open(io.BytesIO(raw))
        kind = image.format
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValidationError(
            {"image": ["This isn't a photo we can read. Use JPEG or PNG."]}
        ) from None
    if kind not in ACCEPTED:
        raise ValidationError({"image": ["Use a JPEG, PNG or WebP photo."]})
    image = ImageOps.exif_transpose(image).convert("RGB")
    side = settings.LEDGER_IMAGE_MAX_SIDE
    if max(image.size) > side:
        image.thumbnail((side, side), Image.Resampling.LANCZOS)
    if min(image.size) < 300:
        raise ValidationError({"image": ["This photo is too small to read. Take it closer."]})
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return Photo(out.getvalue(), image.width, image.height, hashlib.sha256(raw).hexdigest())


def store(workspace, page_id, photo: Photo) -> str:
    from apps.ingestion.uploads import upload_storage

    key = f"workspaces/{workspace.id}/ledgers/{page_id}.jpg"
    return upload_storage().save(key, ContentFile(photo.data))
