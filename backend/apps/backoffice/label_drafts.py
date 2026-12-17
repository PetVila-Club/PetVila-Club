"""Descrições pelo rótulo (/admin › Produtos › Descrições pelo rótulo).

A IA lê as fotos do produto (frente, verso, lateral) e escreve marca, resumo, descrição e conservação. O texto fica
como rascunho (LabelDraft) para a equipe revisar, editar e aplicar em lote. Um produto por chamada, para nenhuma
requisição passar do tempo limite do servidor; o painel chama vários em paralelo.
"""

from __future__ import annotations

import json
import logging

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.catalog.models import SKU, LabelDraft, Product
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, require_role

from .photo_import import image_payload, vision_fallback_args

log = logging.getLogger(__name__)

EDIT_ROLES = (Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR)
FIELDS = ("brand", "short_description", "description", "conservation")
LIMITS = {"brand": 80, "short_description": 200}

SYSTEM = """Você escreve o texto das páginas de produto da PetVila, uma loja de produtos para cães.
Vai receber as fotos da embalagem de um produto (frente, verso, laterais). Leia o rótulo e escreva em português do
Brasil, com tom acolhedor, simples e direto, sem exagero.

Regras:
- Use só o que está escrito no rótulo ou é visível na foto. Não invente ingredientes, benefícios, pesos nem
  indicações. Não faça promessas de saúde ou de cura.
- brand: a marca como aparece na embalagem ("" se não der para ler).
- short_description: uma frase de até 150 caracteres que diz o que o produto é e para quem é.
- description: 1 ou 2 parágrafos curtos sobre o produto. Depois, em linhas separadas e só se estiverem no rótulo:
  "Ingredientes: ...", "Composição: ...", "Níveis de garantia: ...", "Modo de usar: ...", "Indicação: ...",
  "Conteúdo: ...". Separe parágrafos e linhas com uma linha em branco.
- conservation: como guardar e validade depois de aberto, só se estiver no rótulo ("" se não estiver).
- missing: o que faltou ler para completar (ex.: "o verso com os ingredientes não aparece nas fotos"), ou "".
"""

SCHEMA = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in (*FIELDS, "missing")},
    "required": [*FIELDS, "missing"],
    "additionalProperties": False,
}


def _context(product: Product) -> str:
    variants = [s.variant_name for s in product.skus.all() if s.variant_name]
    lines = [f"Produto no cadastro: {product.name}"]
    if product.brand:
        lines.append(f"Marca no cadastro: {product.brand}")
    if variants:
        lines.append(f"Variações: {', '.join(variants)}")
    lines.append(f"Categoria: {product.category.path if product.category_id else '-'}")
    return "\n".join(lines)


def ai_call(product: Product, images: list) -> dict:
    """Chama o Claude com as fotos do produto. Separado para os testes trocarem por uma resposta fixa."""
    import anthropic

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=50.0, max_retries=0)
    content = []
    for f in images:
        media_type, data = image_payload(f, side=1400)
        content.append({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}})
    content.append({"type": "text", "text": _context(product) + "\n\nEscreva o texto deste produto a partir das fotos."})
    response = client.beta.messages.create(
        model=settings.PHOTO_VISION_MODEL,
        max_tokens=4000,
        **vision_fallback_args(settings.PHOTO_VISION_MODEL),
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": content}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("a IA recusou a leitura")
    text = next((b.text for b in response.content if b.type == "text"), "")
    return json.loads(text)


def generate(product: Product, actor) -> LabelDraft:
    if not settings.ANTHROPIC_API_KEY:
        raise DomainError("A leitura pela IA está desligada: falta a chave ANTHROPIC_API_KEY no servidor "
                          "(veja docs/importador-fotos.md).")
    images = [i.image for i in product.images.all() if i.image][:5]
    if not images:
        raise DomainError(f"{product.name} não tem foto. Publique as fotos do rótulo pelo Importar fotos.")
    try:
        data = ai_call(product, images)
    except DomainError:
        raise
    except Exception as exc:  # rede, cota, resposta fora do formato
        log.warning("descrição pelo rótulo falhou (produto %s): %s", product.pk, exc)
        raise DomainError(f"Não deu para ler o rótulo de {product.name} agora. Tente de novo em instantes.")
    with transaction.atomic():
        product.label_drafts.filter(status=LabelDraft.Status.PENDING).update(status=LabelDraft.Status.DISCARDED)
        draft = LabelDraft.objects.create(
            product=product, created_by=actor, photos_used=len(images), model=settings.PHOTO_VISION_MODEL,
            missing=str(data.get("missing") or "")[:300],
            **{k: _clip(k, data.get(k)) for k in FIELDS})
    return draft


def _clip(field: str, value) -> str:
    text = str(value or "").strip()
    limit = LIMITS.get(field)
    return text[:limit] if limit else text


def _drafts(ids) -> list[LabelDraft]:
    try:
        ids = [int(x) for x in ids or []]
    except (TypeError, ValueError):
        raise DomainError("Lista inválida.")
    if not ids:
        raise DomainError("Marque pelo menos um produto.")
    return list(LabelDraft.objects.filter(pk__in=ids).select_related("product"))


def apply(ids, mode: str, actor) -> dict:
    """Copia o rascunho para o produto. mode "replace" troca o texto atual; "empty" só preenche campo vazio."""
    if mode not in ("replace", "empty"):
        raise DomainError("Escolha como aplicar.")
    results = []
    now = timezone.now()
    for d in _drafts(ids):
        if d.status != LabelDraft.Status.PENDING:
            results.append({"id": d.pk, "ok": False, "error": "já não está para revisar"})
            continue
        p = d.product
        changed = {}
        for f in FIELDS:
            new = getattr(d, f)
            if not new:
                continue
            if mode == "empty" and (getattr(p, f) or "").strip():
                continue
            if getattr(p, f) != new:
                changed[f] = new
        with transaction.atomic():
            for f, v in changed.items():
                setattr(p, f, v)
            if changed:
                p.save(update_fields=[*changed, "updated_at"])
            d.status = LabelDraft.Status.APPLIED
            d.applied_by = actor
            d.applied_at = now
            d.save(update_fields=["status", "applied_by", "applied_at"])
            audit(actor, "product_text_from_label", p, changes={"fields": sorted(changed), "mode": mode})
        results.append({"id": d.pk, "ok": True, "fields": sorted(changed)})
    ok = sum(1 for r in results if r["ok"])
    return {"applied": ok, "failed": len(results) - ok, "results": results}


def discard(ids, actor) -> dict:
    n = 0
    for d in _drafts(ids):
        if d.status == LabelDraft.Status.PENDING:
            d.status = LabelDraft.Status.DISCARDED
            d.save(update_fields=["status"])
            n += 1
    return {"discarded": n}


def draft_row(d: LabelDraft | None) -> dict | None:
    if d is None:
        return None
    return {"id": d.pk, "status": d.status, "missing": d.missing, "photos_used": d.photos_used,
            "created_at": d.created_at, "applied_at": d.applied_at, **{f: getattr(d, f) for f in FIELDS}}


def product_row(p: Product) -> dict:
    pending = next((d for d in p.label_drafts.all() if d.status == LabelDraft.Status.PENDING), None)
    return {"id": p.pk, "name": p.name, "is_active": p.is_active, "category": p.category.path if p.category_id else "",
            "photos": [i.image.url for i in p.images.all() if i.image],
            "codes": [s.code for s in p.skus.all()],
            "current": {f: getattr(p, f) for f in FIELDS},
            "draft": draft_row(pending)}


# ---------------------------------------------------------------- API do painel


@api_view(["GET"])
def label_products(request):
    """Produtos com foto, com o texto atual e o rascunho para revisar. ?show=empty|draft|all"""
    require_role(request.user, *EDIT_ROLES)
    qs = (Product.objects.filter(images__isnull=False).distinct()
          .select_related("category__parent")
          .prefetch_related("images", Prefetch("skus", queryset=SKU.objects.only("id", "product_id", "code")),
                            Prefetch("label_drafts", queryset=LabelDraft.objects.filter(status=LabelDraft.Status.PENDING)))
          .order_by("-is_active", "name"))
    empty = Q(description="") | Q(short_description="")
    counts = {"empty": qs.filter(empty).count(),
              "draft": qs.filter(label_drafts__status=LabelDraft.Status.PENDING).count(),
              "all": qs.count()}
    show = request.query_params.get("show") or "empty"
    if show == "empty":
        qs = qs.filter(empty)
    elif show == "draft":
        qs = qs.filter(label_drafts__status=LabelDraft.Status.PENDING)
    return Response({"results": [product_row(p) for p in qs], "counts": counts,
                     "vision_enabled": bool(settings.ANTHROPIC_API_KEY)})


@api_view(["POST"])
def label_generate(request):
    """Lê as fotos de um produto e cria o rascunho: {"product": id}."""
    require_role(request.user, *EDIT_ROLES)
    product = (Product.objects.select_related("category__parent").prefetch_related("images", "skus")
               .filter(pk=request.data.get("product")).first())
    if product is None:
        raise DomainError("Produto não encontrado.")
    generate(product, request.user)
    product = Product.objects.prefetch_related("images", "skus", "label_drafts").select_related("category__parent").get(pk=product.pk)
    return Response(product_row(product))


@api_view(["PATCH"])
def label_draft_detail(request, pk: int):
    """Edita o rascunho antes de aplicar."""
    require_role(request.user, *EDIT_ROLES)
    d = LabelDraft.objects.filter(pk=pk, status=LabelDraft.Status.PENDING).first()
    if d is None:
        raise DomainError("Rascunho não encontrado ou já aplicado.")
    fields = [f for f in FIELDS if f in request.data]
    for f in fields:
        setattr(d, f, _clip(f, request.data.get(f)))
    if fields:
        d.save(update_fields=fields)
    return Response(draft_row(d))


@api_view(["POST"])
def label_apply(request):
    """{"ids": [rascunhos], "mode": "replace" | "empty"}."""
    require_role(request.user, *EDIT_ROLES)
    return Response(apply(request.data.get("ids"), request.data.get("mode") or "replace", request.user))


@api_view(["POST"])
def label_discard(request):
    require_role(request.user, *EDIT_ROLES)
    return Response(discard(request.data.get("ids"), request.user))
