"""Envio, compressão e exibição das fotos e vídeos da comunidade.

Foto: girada pelo EXIF, reduzida para no máximo 1600 px no lado maior e salva em JPEG sem metadados (tira GPS e
dados do celular). Vídeo: o original é salvo e comprimido em segundo plano pelo ffmpeg (no máximo 30 s, 720 px no
lado menor, H.264 sem áudio, "faststart" para começar a tocar antes de baixar tudo) e ganha uma capa em JPEG.
Sem ffmpeg no servidor, o vídeo fica como veio se for pequeno; se for grande, é recusado.

As funções `save_upload` e `public_media` servem também ao envio do assinante pela Minha Vila.
"""

from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile, File
from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError

from .models import CommunityMedia

log = logging.getLogger(__name__)

PHOTO_MAX_BYTES = 15 * 1024 * 1024
VIDEO_MAX_BYTES = 200 * 1024 * 1024
VIDEO_MAX_BYTES_NO_FFMPEG = 25 * 1024 * 1024
VIDEO_MAX_SECONDS = 30
PHOTO_MAX_SIDE = 1600
VIDEO_SHORT_SIDE = 720
PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm"}
STORE_LIMIT = 24


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def kind_of(f) -> str:
    ctype = (getattr(f, "content_type", "") or "").lower()
    ext = Path(getattr(f, "name", "") or "").suffix.lower()
    if ctype.startswith("video/") or ext in VIDEO_EXTS:
        return CommunityMedia.Kind.VIDEO
    if ctype.startswith("image/") or ext in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}:
        return CommunityMedia.Kind.PHOTO
    raise DomainError("Envie uma foto (JPG, PNG, WebP) ou um vídeo (MP4, MOV, WebM).")


def framing_from(data) -> dict:
    """Enquadramento escolhido no envio (multipart). Sem escolha, ou com valor estranho, fica no automático."""
    fit = data.get("fit")
    if fit not in (CommunityMedia.Fit.COVER, CommunityMedia.Fit.CONTAIN):
        return {}

    def pct(key: str) -> int:
        try:
            return min(100, max(0, round(float(data.get(key, 50)))))
        except (TypeError, ValueError, OverflowError):
            return 50

    return {"fit": fit, "focus_x": pct("focus_x"), "focus_y": pct("focus_y")}


def _photo_bytes(f) -> tuple[bytes, int, int]:
    from PIL import Image, ImageOps, UnidentifiedImageError

    if f.size > PHOTO_MAX_BYTES:
        raise DomainError("A foto pode ter até 15 MB.")
    try:
        img = Image.open(f)
        img = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError):
        raise DomainError("Não consegui abrir essa foto. Use JPG, PNG ou WebP.")
    if img.mode not in ("RGB", "L"):
        background = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        background.paste(rgba, mask=rgba.split()[-1])
        img = background
    img.thumbnail((PHOTO_MAX_SIDE, PHOTO_MAX_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=84, optimize=True, progressive=True)  # sem exif: some o GPS
    return out.getvalue(), img.width, img.height


def save_upload(media: CommunityMedia, f) -> CommunityMedia:
    """Guarda o arquivo enviado em `media` (ainda não salvo ou já salvo) e dispara a compressão do vídeo."""
    media.kind = kind_of(f)
    media.size_bytes = f.size
    name = uuid.uuid4().hex
    if media.kind == CommunityMedia.Kind.PHOTO:
        data, media.width, media.height = _photo_bytes(f)
        media.file.save(f"{name}.jpg", ContentFile(data), save=False)
        media.size_bytes = len(data)
        media.processing = CommunityMedia.Processing.READY
        media.save()
        return media

    if f.size > VIDEO_MAX_BYTES:
        raise DomainError("O vídeo pode ter até 200 MB. Corte um trecho mais curto no celular e envie de novo.")
    ext = Path(f.name or "").suffix.lower() if Path(f.name or "").suffix.lower() in VIDEO_EXTS else ".mp4"
    if not ffmpeg_available():
        if f.size > VIDEO_MAX_BYTES_NO_FFMPEG:
            raise DomainError("Este servidor ainda não comprime vídeos: envie um vídeo de até 25 MB.")
        media.file.save(f"{name}{ext}", f, save=False)
        media.processing = CommunityMedia.Processing.READY
        media.save()
        return media
    media.file.save(f"originais/{name}{ext}", f, save=False)
    media.processing = CommunityMedia.Processing.PROCESSING
    media.processing_error = ""
    media.save()
    pk = media.pk
    transaction.on_commit(lambda: start_processing(pk))
    return media


def start_processing(pk: int) -> None:
    """Comprime em outro processo, para o envio responder na hora e a compressão não depender do worker web."""
    if getattr(settings, "COMMUNITY_PROCESS_INLINE", False):
        process_video(pk)
        return
    manage = Path(settings.BASE_DIR) / "manage.py"
    subprocess.Popen([sys.executable, str(manage), "process_community_media", "--id", str(pk)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def _probe(path: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "default=noprint_wrappers=1", path],
                         capture_output=True, text=True, timeout=30, check=True).stdout
    info = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    return info


def process_video(pk: int) -> CommunityMedia | None:
    media = CommunityMedia.objects.filter(pk=pk, kind=CommunityMedia.Kind.VIDEO).first()
    if media is None or media.processing != CommunityMedia.Processing.PROCESSING:
        return media
    storage = media.file.storage
    original = media.file.name
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "in" + Path(original).suffix)
            with storage.open(original, "rb") as fh, open(src, "wb") as out:
                shutil.copyfileobj(fh, out)
            dst, poster = os.path.join(tmp, "out.mp4"), os.path.join(tmp, "poster.jpg")
            s = VIDEO_SHORT_SIDE
            scale = (f"scale='if(gt(iw,ih),-2,min({s},iw))':'if(gt(iw,ih),min({s},ih),-2)'")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-t", str(VIDEO_MAX_SECONDS), "-vf", scale,
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-maxrate", "1800k",
                            "-bufsize", "3600k", "-profile:v", "main", "-pix_fmt", "yuv420p", "-an",
                            "-movflags", "+faststart", dst], check=True, capture_output=True, timeout=600)
            info = _probe(dst)
            duration = float(info.get("duration") or 0)
            seek = "1" if duration > 1.5 else "0"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", seek, "-i", dst, "-frames:v", "1", "-q:v", "4", poster],
                           check=True, capture_output=True, timeout=60)
            name = uuid.uuid4().hex
            with open(dst, "rb") as fh:
                media.file.save(f"{name}.mp4", File(fh), save=False)
            with open(poster, "rb") as fh:
                media.poster.save(f"{name}.jpg", File(fh), save=False)
            media.width = int(info.get("width") or 0) or None
            media.height = int(info.get("height") or 0) or None
            media.duration_seconds = Decimal(str(round(duration, 2))) if duration else None
            media.size_bytes = os.path.getsize(dst)
            media.processing = CommunityMedia.Processing.READY
            media.processing_error = ""
            media.save()
        storage.delete(original)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        log.exception("compressão do vídeo %s falhou", pk)
        detail = getattr(exc, "stderr", b"") or b""
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        media.processing = CommunityMedia.Processing.FAILED
        media.processing_error = ("Não consegui ler este vídeo. Tente exportar em MP4 pelo celular. " + str(detail))[:240]
        media.save(update_fields=["processing", "processing_error", "updated_at"])
    return media


def retry_stuck(minutes: int = 20) -> int:
    """Rotina: vídeos que ficaram "comprimindo" (servidor reiniciou no meio) são processados de novo."""
    if not ffmpeg_available():
        return 0
    limit = timezone.now() - timedelta(minutes=minutes)
    stuck = list(CommunityMedia.objects.filter(processing=CommunityMedia.Processing.PROCESSING, updated_at__lt=limit)
                 .values_list("pk", flat=True))
    for pk in stuck:
        process_video(pk)
    return len(stuck)


def delete_files(media: CommunityMedia) -> None:
    names = [f.name for f in (media.file, media.poster) if f]
    storage = media.file.storage
    for name in names:
        transaction.on_commit(lambda name=name: storage.delete(name))


def public_media(placement: str = "home"):
    """O que a loja pode mostrar, na ordem do painel."""
    return (CommunityMedia.objects.filter(status=CommunityMedia.Status.APPROVED, show_in_store=True, consent_store=True,
                                          processing=CommunityMedia.Processing.READY)
            .exclude(file="").order_by("position", "-created_at")[:STORE_LIMIT])


def next_position() -> int:
    last = CommunityMedia.objects.order_by("-position").values_list("position", flat=True).first()
    return (last + 1) if last is not None else 0
