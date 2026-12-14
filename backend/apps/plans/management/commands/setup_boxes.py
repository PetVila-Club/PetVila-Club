"""Aplica a estrutura dos três boxes (idempotente; roda a cada subida pelo entrypoint).

Versão 1 (01/12/2026): três boxes Happy, Essential e Care.
Versão 2 (13/12/2026, pedido do Felipe): categorias de composição revistas (Brinquedos, Mordedores resistentes,
Mordedores naturais, Higiene e limpeza, Complementos alimentares, Snacks naturais, Cuidado e bem-estar) e
identidade de cada box.

O que faz:
- cria as categorias de kit e move os produtos das categorias de kit antigas (de-para em boxes.py); mordedores da
  categoria antiga "mordedor" vão para Mordedores naturais ou resistentes pela categoria do menu da loja;
- atualiza nome, propósito, descrição, teto e categorias elegíveis dos três boxes;
- banco novo: cria oferta e composição em RASCUNHO por box (publicar continua sendo ato do Gestor no painel);
- banco que já tinha a versão anterior: preços não mudam (nenhuma oferta nova). Cada box ganha uma composição nova
  com as vagas revistas. Se o box já tinha composição publicada, a nova entra publicada no lugar dela (os produtos
  saíram das categorias antigas, então a composição antiga deixaria a curadoria sem candidato) e fica na auditoria.
  Rascunhos antigos são arquivados.

Versão 3 (14/12/2026, pedido do Felipe): categoria única. O menu da loja vira a árvore de categorias que manda em
tudo (loja, boxes, curadoria, precificação, NF-e); ver apps/catalog/unify.py. As vagas dos boxes passam a apontar para
as subcategorias equivalentes e cada produto fica com um só campo de categoria.

Nada é apagado. Marca de execução na chave operacional `boxes_setup_version`.
"""

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.catalog.models import Category, Product
from apps.catalog.unify import unify_categories
from apps.core.models import OperationalSetting
from apps.core.services import audit
from apps.plans.boxes import (BENEFITS, BOXES, COMMITMENT_OPTIONS, KIT_CATEGORIES, LEGACY_CATEGORY_MAP,
                              MORDEDOR_LEGACY, NATURAL_STORE_SLUGS, OUT_OF_BOXES, TERMS)
from apps.plans.models import CompositionVersion, OfferPrice, OfferVersion, Plan

VERSION = 3
MARK = "boxes_setup_version"


def _kit_categories() -> dict[str, Category]:
    cats = {}
    for slug, name, sort, description, shared in KIT_CATEGORIES:
        cat, created = Category.objects.get_or_create(
            slug=slug, defaults={"name": name, "sort": sort, "description": description})
        fields = []
        for field, value in (("is_kit_category", True), ("show_in_store", True), ("shared_between_boxes", shared)):
            if getattr(cat, field) != value:
                setattr(cat, field, value)
                fields.append(field)
        if not cat.description:
            cat.description = description
            fields.append("description")
        if fields:
            cat.save(update_fields=[*fields, "updated_at"])
        cats[slug] = cat
    return cats


def _move_legacy_products(cats: dict[str, Category]) -> int:
    moved = 0
    for old_slug, new_slug in LEGACY_CATEGORY_MAP.items():
        old = Category.objects.filter(slug=old_slug).first()
        if old is None or old.slug in cats:
            continue
        moved += Product.objects.filter(category=old).update(category=cats[new_slug])
        old.is_kit_category = False
        old.show_in_store = False
        old.shared_between_boxes = False
        old.save(update_fields=["is_kit_category", "show_in_store", "shared_between_boxes", "updated_at"])
    old = Category.objects.filter(slug=MORDEDOR_LEGACY).first()
    if old is not None and old.slug not in cats:
        products = Product.objects.filter(category=old)
        moved += products.filter(store_category__slug__in=NATURAL_STORE_SLUGS).update(category=cats["mordedor-natural"])
        moved += products.update(category=cats["mordedor-resistente"])
        old.is_kit_category = False
        old.show_in_store = False
        old.save(update_fields=["is_kit_category", "show_in_store", "updated_at"])
    for slug, name in OUT_OF_BOXES.items():
        cat = Category.objects.filter(slug=slug).first()
        if cat is not None and cat.is_kit_category:
            cat.is_kit_category = False
            cat.shared_between_boxes = False
            cat.name = name
            cat.save(update_fields=["is_kit_category", "shared_between_boxes", "name", "updated_at"])
    return moved


def _new_composition(plan: Plan, data: dict, cats: dict[str, Category], note: str) -> CompositionVersion:
    version = (plan.compositions.aggregate(m=Max("version"))["m"] or 0) + 1
    comp = CompositionVersion.objects.create(plan=plan, version=version, notes=note)
    for i, (label, slugs, qty) in enumerate(data["slots"], start=1):
        line = comp.lines.create(label=label, quantity=qty, sort=i * 10)
        line.eligible_categories.set([cats[s] for s in slugs])
    return comp


def apply_boxes(*, first_run: bool = True) -> dict:
    cats = _kit_categories()
    moved = _move_legacy_products(cats)
    plans, published = {}, []
    for code, data in BOXES.items():
        plan, _ = Plan.objects.update_or_create(code=code, defaults={
            "name": data["name"], "tagline": data["tagline"], "purpose": data["purpose"],
            "description": data["description"], "sort": data["sort"], "highlight": data["highlight"],
            "max_cost_cents": data["max_cost_cents"], "is_active": True,
            "base_item_count": sum(qty for _, _, qty in data["slots"]),
        })
        plan.eligible_categories.set([cats[s] for s in data["categories"]])
        plans[code] = plan
        if first_run or not plan.offers.exists():
            offer_version = (plan.offers.aggregate(m=Max("version"))["m"] or 0) + 1
            offer = OfferVersion.objects.create(
                plan=plan, version=offer_version, price_cents=data["prices"][1], commitment_options=COMMITMENT_OPTIONS,
                shipping_cents=0, benefits=BENEFITS, terms=TERMS,
                internal_notes="Tabela dos três boxes (briefing de 01/12/2026). Aprovar e publicar no painel.",
            )
            OfferPrice.objects.bulk_create([OfferPrice(offer=offer, commitment_months=m, price_cents=v)
                                            for m, v in data["prices"].items()])
        current = plan.current_composition()
        if first_run or current is None:
            plan.compositions.filter(status__in=["draft", "in_review", "approved"]).update(status="archived")
            _new_composition(plan, data, cats, "Vagas de referência dos três boxes (categorias de 13/12/2026).")
            continue
        # Banco com composição publicada: troca pelas vagas revistas, sem deixar a curadoria sem candidato.
        plan.compositions.filter(status__in=["draft", "in_review", "approved"]).update(status="archived")
        comp = _new_composition(plan, data, cats,
                                "Categorias e identidade dos boxes revistas a pedido do Felipe (13/12/2026). "
                                "Publicada pela atualização do sistema; produtos escolhidos do estoque no /admin.")
        now = timezone.now()
        comp.status = CompositionVersion.Status.PUBLISHED
        comp.previous = current
        comp.valid_from = now
        comp.approved_at = now
        comp.published_at = now
        comp.save()
        audit(None, "composition_published", comp, reason="setup_boxes v2: categorias revistas (13/12/2026)",
              changes={"previous": current.pk})
        published.append(code)
    return {"plans": plans, "categories": cats, "moved_products": moved, "published": published}


class Command(BaseCommand):
    help = "Cria ou atualiza a estrutura dos três boxes (Happy, Essential, Care)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Aplica de novo mesmo se já aplicado.")

    @transaction.atomic
    def handle(self, *args, **options):
        mark = OperationalSetting.objects.filter(key=MARK).first()
        current = mark.value if mark else 0
        if current >= VERSION and not options["force"]:
            self.stdout.write("Três boxes já aplicados.")
            return
        result = None
        if current < 2:
            # Estrutura dos boxes (v1/v2). Depois da categoria única (v3) não roda de novo: recriaria as categorias
            # de box antigas.
            result = apply_boxes(first_run=mark is None)
        unified = unify_categories()
        OperationalSetting.objects.update_or_create(
            key=MARK, defaults={"value": VERSION, "description": "Estrutura dos três boxes aplicada (não editar)."})
        if result:
            self.stdout.write(self.style.SUCCESS(
                f"Três boxes aplicados. {result['moved_products']} produto(s) mudaram de categoria de kit. "
                + (f"Composição nova publicada em: {', '.join(result['published'])}." if result["published"]
                   else "Ofertas e composições novas estão em rascunho: aprove e publique no painel.")))
        self.stdout.write(self.style.SUCCESS(
            f"Categoria única aplicada (v{VERSION}): {unified['moved_products']} produto(s) na árvore, "
            f"{unified['lines_changed']} vaga(s) de box atualizadas, {len(unified['archived'])} categoria(s) de box "
            f"arquivadas, {len(unified['review'])} produto(s) para revisar."))
