"""Importador de fotos de produtos em lote (/admin › Produtos › Importar fotos).

Fluxo: a equipe envia várias fotos de uma vez; cada foto vira um PhotoImport com uma sugestão de produto; a equipe
confere, corrige o que precisar e publica as marcadas de uma vez. Publicar transforma a foto numa ProductImage do
produto escolhido, com as mesmas regras da galeria (até MAX_PRODUCT_IMAGES por produto).

De onde vem a sugestão, da mais segura para a menos segura:
1. código de barras lido na foto (pelo navegador) ou EAN no nome do arquivo, comparado ao EAN/GTIN dos SKUs;
2. código do SKU no nome do arquivo (ex.: "BIO-OSS-2.jpg");
3. nome do arquivo parecido com o nome do produto (ex.: "ossinho-carne-300g.jpg");
4. rótulo lido pela IA (Claude), quando ANTHROPIC_API_KEY está configurada. É chamada foto a foto pelo painel,
   para nenhuma requisição passar do tempo limite do servidor.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.forms import ImageField as ImageFormField
from django.utils import timezone
from rest_framework import parsers
from rest_framework.decorators import api_view, parser_classes
from rest_framework.response import Response

from apps.catalog.models import MAX_PRODUCT_IMAGES, SKU, PhotoImport, Product, ProductImage
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, require_role

log = logging.getLogger(__name__)

MAX_FILES_PER_UPLOAD = 60
MAX_FILE_BYTES = 15 * 1024 * 1024
CONFIDENT = 90  # a partir daqui a foto já vem marcada para publicar
MIN_NAME_SCORE = 0.5

# Palavras que câmeras, celulares e apps colocam no nome do arquivo e não dizem nada sobre o produto.
NOISE = {
    "img", "image", "imagem", "foto", "photo", "pic", "dsc", "dscn", "dcim", "pxl", "whatsapp", "screenshot",
    "captura", "tela", "edit", "editada", "copia", "copy", "final", "jpg", "jpeg", "png", "webp", "heic",
    "de", "da", "do", "das", "dos", "e", "com", "para", "pra", "the", "and", "a", "o", "as", "os", "em", "no", "na",
    "frente", "verso", "costas", "lado", "produto", "petvila",
}


def normalize(text: str) -> str:
    """Minúsculas, sem acento e só letras/números separados por espaço."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def tokens(text: str) -> list[str]:
    out = []
    for t in normalize(text).split():
        if t in NOISE or len(t) < 2:
            continue
        if t.isdigit() and len(t) < 2:
            continue
        out.append(t)
    return out


def stem(filename: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]{2,5}$", "", filename or "")


# ---------------------------------------------------------------- catálogo para comparar


@dataclass
class Candidate:
    product_id: int
    name: str
    brand: str
    is_active: bool
    codes: list[str] = field(default_factory=list)   # códigos de SKU
    gtins: list[str] = field(default_factory=list)
    variants: list[str] = field(default_factory=list)
    words: set[str] = field(default_factory=set)


def catalog() -> list[Candidate]:
    rows: dict[int, Candidate] = {}
    for p in Product.objects.order_by("name"):
        rows[p.pk] = Candidate(p.pk, p.name, p.brand, p.is_active)
    for s in SKU.objects.only("product_id", "code", "gtin", "variant_name"):
        c = rows.get(s.product_id)
        if c is None:
            continue
        c.codes.append(s.code)
        if s.gtin:
            c.gtins.append(s.gtin.strip())
        if s.variant_name:
            c.variants.append(s.variant_name)
    for c in rows.values():
        c.words = set(tokens(" ".join([c.name, c.brand, *c.variants])))
    return list(rows.values())


def _digits_variants(code: str) -> set[str]:
    d = re.sub(r"\D", "", code or "")
    if not d:
        return set()
    return {d, d.lstrip("0")}


# ---------------------------------------------------------------- sugestão sem IA


@dataclass
class Suggestion:
    product_id: int | None = None
    source: str = ""
    confidence: int = 0
    note: str = ""
    alternatives: list[dict] = field(default_factory=list)


def _by_gtin(found: list[str], cands: list[Candidate]) -> Candidate | None:
    wanted = set()
    for code in found:
        wanted |= _digits_variants(code)
    wanted.discard("")
    if not wanted:
        return None
    for c in cands:
        for g in c.gtins:
            if _digits_variants(g) & wanted:
                return c
    return None


def _by_sku(name: str, cands: list[Candidate]) -> Candidate | None:
    flat = "-" + re.sub(r"[^A-Z0-9]+", "-", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().upper()) + "-"
    best, best_len = None, 0
    for c in cands:
        for code in c.codes:
            key = re.sub(r"[^A-Z0-9]+", "-", code.upper()).strip("-")
            if len(key) < 3:
                continue
            if f"-{key}-" in flat and len(key) > best_len:
                best, best_len = c, len(key)
    return best


def _word_match(a: str, b: str) -> bool:
    if a == b:
        return True
    # plural/singular e abreviações simples: "petiscos" ~ "petisco", "frang" ~ "frango"
    return len(a) >= 4 and len(b) >= 4 and (a.startswith(b) or b.startswith(a))


def name_scores(name: str, cands: list[Candidate]) -> list[tuple[float, Candidate]]:
    words = tokens(stem(name))
    words = [w for w in words if not w.isdigit() or len(w) >= 2]
    if not words:
        return []
    out = []
    for c in cands:
        if not c.words:
            continue
        hit_file = sum(1 for w in words if any(_word_match(w, x) for x in c.words))
        if not hit_file:
            continue
        hit_prod = sum(1 for x in c.words if any(_word_match(w, x) for w in words))
        precision = hit_file / len(words)
        recall = hit_prod / len(c.words)
        score = 2 * precision * recall / (precision + recall)
        if c.is_active:
            score += 0.01  # desempate: produto ativo antes de arquivado
        out.append((score, c))
    out.sort(key=lambda x: (-x[0], x[1].name))
    return out


def suggest(name: str, codes: list[str], cands: list[Candidate] | None = None) -> Suggestion:
    cands = catalog() if cands is None else cands
    if codes:
        c = _by_gtin(codes, cands)
        if c:
            return Suggestion(c.product_id, PhotoImport.Source.BARCODE, 100, f"Código de barras {codes[0]} na foto.")
    in_name = re.findall(r"(?<!\d)\d{8,14}(?!\d)", name)
    if in_name:
        c = _by_gtin(in_name, cands)
        if c:
            return Suggestion(c.product_id, PhotoImport.Source.EAN, 100, f"EAN {in_name[0]} no nome do arquivo.")
    c = _by_sku(stem(name), cands)
    if c:
        return Suggestion(c.product_id, PhotoImport.Source.SKU, 95, "Código do SKU no nome do arquivo.")
    ranked = name_scores(name, cands)
    alts = [{"id": c.product_id, "name": c.name, "score": round(min(s, 1) * 100)} for s, c in ranked[:4]]
    if ranked and ranked[0][0] >= MIN_NAME_SCORE:
        top, cand = ranked[0]
        second = ranked[1][0] if len(ranked) > 1 else 0
        conf = round(50 + 40 * min(top, 1))
        if second >= top - 0.05:
            conf = min(conf, 60)  # dois produtos quase empatados: pede conferência
        return Suggestion(cand.product_id, PhotoImport.Source.NAME, conf, "Nome do arquivo parecido com o do produto.",
                          [a for a in alts if a["id"] != cand.product_id][:3])
    return Suggestion(alternatives=alts[:3])


def apply_suggestion(photo: PhotoImport, s: Suggestion) -> None:
    if photo.source == PhotoImport.Source.MANUAL:
        return  # quem escolheu à mão não perde a escolha numa nova sugestão
    photo.suggested_product_id = s.product_id
    photo.product_id = s.product_id
    photo.source = s.source
    photo.confidence = s.confidence
    photo.note = s.note[:300]
    photo.alternatives = s.alternatives


# ---------------------------------------------------------------- envio


def _clean_codes(raw) -> list[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = [raw]
    if not isinstance(raw, list):
        return []
    return [re.sub(r"\D", "", str(x))[:14] for x in raw if re.sub(r"\D", "", str(x))][:5]


@transaction.atomic
def upload(files, codes_by_index: dict[int, list[str]], actor) -> dict:
    """Recebe as fotos, guarda e sugere o produto de cada uma. Foto repetida (mesmo arquivo) é ignorada."""
    if not files:
        raise DomainError("Escolha pelo menos uma foto.")
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise DomainError(f"Envie até {MAX_FILES_PER_UPLOAD} fotos por vez.")
    cands = catalog()
    checker = ImageFormField()
    created, skipped = [], []
    for i, f in enumerate(files):
        name = getattr(f, "name", "foto")
        if f.size > MAX_FILE_BYTES:
            skipped.append({"file": name, "reason": "maior que 15 MB"})
            continue
        try:
            checker.clean(f)
        except ValidationError:
            skipped.append({"file": name, "reason": "não é uma imagem JPG, PNG ou WebP"})
            continue
        f.seek(0)
        digest = hashlib.sha256()
        for chunk in f.chunks():
            digest.update(chunk)
        f.seek(0)
        h = digest.hexdigest()
        dup = (PhotoImport.objects.filter(content_hash=h)
               .filter(Q(status=PhotoImport.Status.PENDING)
                       | Q(status=PhotoImport.Status.PUBLISHED, published_image__isnull=False)).first())
        if dup:
            where = "já está na lista" if dup.status == PhotoImport.Status.PENDING else "já foi publicada"
            skipped.append({"file": name, "reason": f"essa foto {where}"})
            continue
        photo = PhotoImport(image=f, original_name=name[:255], content_hash=h,
                            codes=_clean_codes(codes_by_index.get(i, [])), uploaded_by=actor)
        apply_suggestion(photo, suggest(name, photo.codes, cands))
        if not settings.ANTHROPIC_API_KEY:
            photo.vision_status = "off"
        photo.save()
        created.append(photo)
    if created:
        audit(actor, "photo_import_uploaded", created[0], changes={"count": len(created), "skipped": len(skipped)})
    return {"created": [p.pk for p in created], "skipped": skipped}


# ---------------------------------------------------------------- leitura do rótulo pela IA

VISION_SYSTEM = """Você ajuda a loja PetVila (produtos para cães) a identificar qual produto do catálogo aparece numa foto.
Leia a embalagem: marca, nome, sabor, peso/tamanho e o código de barras, se der para ver.
Escolha no catálogo abaixo o produto que é a mesma coisa da foto. Se nada do catálogo combinar com segurança,
responda product_id null. Não invente: confiança alta só quando marca e nome batem.

Catálogo (id | produto | marca | variantes | EAN):
"""

VISION_SCHEMA = {
    "type": "object",
    "properties": {
        "product_id": {"type": ["integer", "null"]},
        "confidence": {"type": "integer"},
        "read_text": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["product_id", "confidence", "read_text", "reason"],
    "additionalProperties": False,
}


def _catalog_text(cands: list[Candidate]) -> str:
    lines = []
    for c in cands:
        if not c.is_active:
            continue
        lines.append(" | ".join([str(c.product_id), c.name, c.brand or "-", ", ".join(c.variants) or "-",
                                 ", ".join(c.gtins) or "-"]))
    return "\n".join(lines)


def image_payload(field_file, side: int = 1280) -> tuple[str, str]:
    """Foto reduzida (lado maior 1280 px, JPEG): mais rápida e mais barata para a IA ler."""
    from PIL import Image, ImageOps

    with field_file.open("rb") as fh:
        img = Image.open(fh)
        img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((side, side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return "image/jpeg", base64.standard_b64encode(buf.getvalue()).decode()


# Modelos que aceitam o fallback do servidor (outro modelo assume se a leitura for recusada). O Haiku não aceita.
FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5")


def vision_fallback_args(model: str) -> dict:
    if model in FALLBACK_MODELS:
        return {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    return {}


def vision_call(photo: PhotoImport, cands: list[Candidate]) -> dict:
    """Chama o Claude com a foto e o catálogo. Separado para os testes trocarem por uma resposta fixa."""
    import anthropic

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=45.0, max_retries=1)
    media_type, data = image_payload(photo.image)
    response = client.beta.messages.create(
        model=settings.PHOTO_VISION_MODEL,
        max_tokens=2000,
        **vision_fallback_args(settings.PHOTO_VISION_MODEL),
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": VISION_SCHEMA}},
        system=[{"type": "text", "text": VISION_SYSTEM + _catalog_text(cands), "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}},
            {"type": "text", "text": f"Arquivo: {photo.original_name}. Qual produto do catálogo é este?"},
        ]}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("a IA recusou a leitura")
    text = next((b.text for b in response.content if b.type == "text"), "")
    return json.loads(text)


def identify(photo: PhotoImport) -> PhotoImport:
    """Lê o rótulo da foto pela IA e atualiza a sugestão, se ficar melhor que a atual."""
    if photo.status != PhotoImport.Status.PENDING:
        raise DomainError("Essa foto não está mais para revisar.")
    if not settings.ANTHROPIC_API_KEY:
        photo.vision_status = "off"
        photo.save(update_fields=["vision_status"])
        return photo
    cands = catalog()
    valid = {c.product_id: c for c in cands if c.is_active}
    try:
        data = vision_call(photo, cands)
    except Exception as exc:  # rede, cota, resposta fora do formato: a foto segue sem a leitura
        log.warning("leitura do rótulo falhou (foto %s): %s", photo.pk, exc)
        photo.vision_status = "failed"
        photo.save(update_fields=["vision_status"])
        return photo
    photo.vision_status = "done"
    pid = data.get("product_id")
    conf = max(0, min(100, int(data.get("confidence") or 0)))
    read = (data.get("read_text") or "").strip()
    reason = (data.get("reason") or "").strip()
    if pid in valid and conf >= 40 and conf > photo.confidence:
        apply_suggestion(photo, Suggestion(pid, PhotoImport.Source.VISION, min(conf, 98),
                                           f"Rótulo: {read}"[:300] if read else reason[:300], photo.alternatives))
    elif not photo.suggested_product_id and read:
        photo.note = f"Rótulo: {read}. Nenhum produto do catálogo bateu."[:300]
    photo.save()
    return photo


# ---------------------------------------------------------------- revisão e publicação


def choose(photo: PhotoImport, product_id, actor) -> PhotoImport:
    if photo.status != PhotoImport.Status.PENDING:
        raise DomainError("Essa foto não está mais para revisar.")
    if product_id in (None, ""):
        photo.product = None
    else:
        product = Product.objects.filter(pk=product_id).first()
        if product is None:
            raise DomainError("Produto não encontrado.")
        photo.product = product
    if photo.product_id != photo.suggested_product_id:
        photo.source = PhotoImport.Source.MANUAL
    photo.save(update_fields=["product", "source"])
    return photo


def _pending(ids) -> list[PhotoImport]:
    try:
        ids = [int(x) for x in ids or []]
    except (TypeError, ValueError):
        raise DomainError("Lista de fotos inválida.")
    if not ids:
        raise DomainError("Marque pelo menos uma foto.")
    photos = list(PhotoImport.objects.filter(pk__in=ids).select_related("product").order_by("created_at", "id"))
    if len(photos) != len(set(ids)):
        raise DomainError("Algumas fotos não existem mais. Atualize a lista.")
    return photos


def publish(ids, mode: str, actor) -> dict:
    """Publica as fotos marcadas no produto escolhido de cada uma.

    mode: "first" (entram como principal, na ordem do envio), "last" (depois das atuais) ou "replace" (tiram as
    fotos atuais do produto). Cada produto é tratado à parte: um que falha não impede os outros.
    """
    if mode not in ("first", "last", "replace"):
        raise DomainError("Escolha como as fotos entram na galeria.")
    photos = _pending(ids)
    results = []
    groups: dict[int, list[PhotoImport]] = {}
    for p in photos:
        if p.status != PhotoImport.Status.PENDING:
            results.append({"id": p.pk, "ok": False, "error": "já não está para revisar"})
        elif not p.product_id:
            results.append({"id": p.pk, "ok": False, "error": "sem produto escolhido"})
        else:
            groups.setdefault(p.product_id, []).append(p)
    for product_id, group in groups.items():
        try:
            _publish_group(Product.objects.get(pk=product_id), group, mode, actor)
            results.extend({"id": p.pk, "ok": True} for p in group)
        except DomainError as exc:
            results.extend({"id": p.pk, "ok": False, "error": str(exc)} for p in group)
    ok = sum(1 for r in results if r["ok"])
    return {"published": ok, "failed": len(results) - ok, "results": results}


@transaction.atomic
def _publish_group(product: Product, group: list[PhotoImport], mode: str, actor) -> None:
    product = Product.objects.select_for_update().get(pk=product.pk)
    current = list(product.images.order_by("position", "id"))
    keep = [] if mode == "replace" else current
    if len(keep) + len(group) > MAX_PRODUCT_IMAGES:
        free = MAX_PRODUCT_IMAGES - len(keep)
        raise DomainError(f"{product.name} já tem {len(keep)} fotos (máximo {MAX_PRODUCT_IMAGES}); "
                          + (f"cabem mais {free}." if free > 0 else "use \"substituir as atuais\" ou remova alguma."))
    removed = []
    if mode == "replace":
        for img in current:
            removed.append(img.image.name)
            img.delete()
    new = [ProductImage(product=product, position=0) for _ in group]
    for img, photo in zip(new, group):
        img.image.name = photo.image.name  # o mesmo arquivo, sem cópia
    ordered = new + keep if mode == "first" else keep + new
    for i, img in enumerate(ordered):
        img.position = i
        img.save()
    now = timezone.now()
    for img, photo in zip(new, group):
        photo.status = PhotoImport.Status.PUBLISHED
        photo.published_image = img
        photo.published_at = now
        photo.save(update_fields=["status", "published_image", "published_at"])
    to_delete = [n for n in removed if n]
    if to_delete:
        storage = ProductImage._meta.get_field("image").storage
        transaction.on_commit(lambda: [storage.delete(n) for n in to_delete])
    audit(actor, "product_images_imported", product,
          changes={"count": len(group), "mode": mode, "files": [p.original_name for p in group]})


def discard(ids, actor) -> dict:
    photos = [p for p in _pending(ids) if p.status == PhotoImport.Status.PENDING]
    names = []
    for p in photos:
        names.append(p.image.name)
        p.status = PhotoImport.Status.DISCARDED
        p.save(update_fields=["status"])
    storage = PhotoImport._meta.get_field("image").storage
    transaction.on_commit(lambda: [storage.delete(n) for n in names if n])
    if photos:
        audit(actor, "photo_import_discarded", photos[0], changes={"count": len(photos)})
    return {"discarded": len(photos)}


def row(p: PhotoImport) -> dict:
    url = p.image.url if p.image else ""

    def prod(x):
        if not x:
            return None
        return {"id": x.pk, "name": x.name, "is_active": x.is_active, "picture": x.picture,
                "photos": len(x.images.all()), "brand": x.brand}

    return {
        "id": p.pk, "url": url, "file": p.original_name, "status": p.status, "codes": p.codes,
        "product": prod(p.product), "suggested": prod(p.suggested_product),
        "source": p.source, "source_label": p.get_source_display(), "confidence": p.confidence, "note": p.note,
        "alternatives": p.alternatives, "vision_status": p.vision_status,
        "created_at": p.created_at, "published_at": p.published_at,
    }


# ---------------------------------------------------------------- API do painel

EDIT_ROLES = (Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR)


def _get(pk) -> PhotoImport:
    photo = PhotoImport.objects.select_related("product", "suggested_product").filter(pk=pk).first()
    if photo is None:
        raise DomainError("Foto não encontrada.")
    return photo


@api_view(["GET", "POST"])
@parser_classes([parsers.MultiPartParser, parsers.FormParser, parsers.JSONParser])
def photo_imports(request):
    """GET: fotos para revisar (ou ?status=published, as últimas publicadas). POST: envia fotos (campo `images`).

    O campo opcional `codes` é um JSON {"<posição do arquivo>": ["789..."]} com os códigos de barras que o navegador
    leu em cada foto.
    """
    require_role(request.user, *EDIT_ROLES)
    if request.method == "POST":
        files = request.FILES.getlist("images")
        raw = request.data.get("codes") or "{}"
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            codes = {int(k): _clean_codes(v) for k, v in (parsed or {}).items()}
        except (TypeError, ValueError, AttributeError):
            codes = {}
        return Response(upload(files, codes, request.user), status=201)
    status = request.query_params.get("status") or PhotoImport.Status.PENDING
    qs = (PhotoImport.objects.filter(status=status)
          .select_related("product", "suggested_product")
          .prefetch_related("product__images", "suggested_product__images"))
    if status == PhotoImport.Status.PUBLISHED:
        qs = qs.order_by("-published_at", "-id")[:120]
    else:
        qs = qs.order_by("created_at", "id")
    counts = {s: PhotoImport.objects.filter(status=s).count()
              for s in (PhotoImport.Status.PENDING, PhotoImport.Status.PUBLISHED)}
    return Response({"results": [row(p) for p in qs], "counts": counts,
                     "vision_enabled": bool(settings.ANTHROPIC_API_KEY), "confident": CONFIDENT,
                     "max_per_product": MAX_PRODUCT_IMAGES})


@api_view(["PATCH"])
def photo_import_detail(request, pk: int):
    """Troca o produto da foto: {"product": id} ou {"product": null}."""
    require_role(request.user, *EDIT_ROLES)
    return Response(row(choose(_get(pk), request.data.get("product"), request.user)))


@api_view(["POST"])
def photo_import_identify(request, pk: int):
    """Lê o rótulo da foto pela IA (uma foto por chamada)."""
    require_role(request.user, *EDIT_ROLES)
    return Response(row(identify(_get(pk))))


@api_view(["POST"])
def photo_imports_publish(request):
    """{"ids": [...], "mode": "first" | "last" | "replace"}."""
    require_role(request.user, *EDIT_ROLES)
    return Response(publish(request.data.get("ids"), request.data.get("mode") or "first", request.user))


@api_view(["POST"])
def photo_imports_discard(request):
    require_role(request.user, *EDIT_ROLES)
    return Response(discard(request.data.get("ids"), request.user))


@api_view(["GET"])
def photo_import_catalog(request):
    """Lista leve de produtos para escolher à mão (busca feita na tela)."""
    require_role(request.user, *EDIT_ROLES)
    out = []
    for p in Product.objects.prefetch_related("skus", "images").order_by("-is_active", "name"):
        skus = list(p.skus.all())
        out.append({"id": p.pk, "name": p.name, "brand": p.brand, "is_active": p.is_active, "picture": p.picture,
                    "photos": len(p.images.all()), "codes": [s.code for s in skus],
                    "gtins": [s.gtin for s in skus if s.gtin],
                    "variants": [s.variant_name for s in skus if s.variant_name]})
    return Response({"results": out})
