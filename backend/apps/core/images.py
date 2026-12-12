"""Fotos enviadas por clientes: valida, corrige a rotação, reduz o tamanho e tira os metadados (EXIF com GPS,
modelo do celular etc.) antes de gravar. Assim a foto de um cliente nunca expõe onde ela foi tirada."""

from __future__ import annotations

import io
import uuid

from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

from .exceptions import DomainError

MAX_UPLOAD_BYTES = 12 * 1024 * 1024
MAX_SIDE = 1600


def clean_customer_photo(f, *, max_side: int = MAX_SIDE, prefix: str = "foto") -> ContentFile:
    """Devolve um JPEG novo, sem metadados, com no máximo `max_side` px no lado maior."""
    if f is None:
        raise DomainError("Escolha uma foto.")
    if f.size > MAX_UPLOAD_BYTES:
        raise DomainError("A foto pode ter até 12 MB.")
    try:
        img = Image.open(f)
        img.load()
    except (UnidentifiedImageError, OSError):
        raise DomainError("Esse arquivo não é uma foto válida. Use JPG, PNG, WebP ou HEIC convertido para JPG.")
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        background = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        background.paste(rgba, mask=rgba.split()[-1])
        img = background
    elif img.mode == "L":
        img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=86, optimize=True)  # sem exif=: metadados ficam de fora
    return ContentFile(out.getvalue(), name=f"{prefix}-{uuid.uuid4().hex[:12]}.jpg")
