"""Aplica a estrutura dos três boxes uma única vez (idempotente; roda a cada subida pelo entrypoint).

- cria as categorias de kit novas e move os produtos das categorias de kit antigas (de-para em boxes.py);
- cria o Vila Happy e atualiza nome, propósito, descrição, teto e categorias elegíveis dos três boxes;
- cria uma oferta em RASCUNHO por box com a tabela de preços por modalidade e uma composição em RASCUNHO com as
  vagas de referência. Publicar continua sendo ato do Gestor no painel (COM-01), com registro da aprovação.

Nada é apagado: ofertas, composições e categorias antigas ficam como estão (as publicadas seguem vigentes até a
nova ser publicada). Marca de execução na chave operacional `boxes_setup_version`.
"""

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Max

from apps.catalog.models import Category, Product
from apps.core.models import OperationalSetting
from apps.plans.boxes import BENEFITS, BOXES, COMMITMENT_OPTIONS, KIT_CATEGORIES, LEGACY_CATEGORY_MAP, TERMS
from apps.plans.models import CompositionVersion, OfferPrice, OfferVersion, Plan

VERSION = 1
MARK = "boxes_setup_version"


def apply_boxes(*, create_drafts: bool = True) -> dict:
    cats = {}
    for slug, name, sort in KIT_CATEGORIES:
        cat, created = Category.objects.get_or_create(slug=slug, defaults={"name": name, "sort": sort})
        if not cat.is_kit_category or not cat.show_in_store:
            cat.is_kit_category = True
            cat.show_in_store = True
            cat.save(update_fields=["is_kit_category", "show_in_store", "updated_at"])
        cats[slug] = cat
    moved = 0
    for old_slug, new_slug in LEGACY_CATEGORY_MAP.items():
        old = Category.objects.filter(slug=old_slug).first()
        if old is None:
            continue
        moved += Product.objects.filter(category=old).update(category=cats[new_slug])
        old.is_kit_category = False
        old.show_in_store = False
        old.save(update_fields=["is_kit_category", "show_in_store", "updated_at"])

    plans = {}
    for code, data in BOXES.items():
        plan, _ = Plan.objects.update_or_create(code=code, defaults={
            "name": data["name"], "tagline": data["tagline"], "purpose": data["purpose"],
            "description": data["description"], "sort": data["sort"], "highlight": data["highlight"],
            "max_cost_cents": data["max_cost_cents"], "is_active": True,
            "base_item_count": sum(qty for _, _, qty in data["slots"]),
        })
        plan.eligible_categories.set([cats[s] for s in data["categories"]])
        plans[code] = plan
        if not create_drafts:
            continue
        offer_version = (plan.offers.aggregate(m=Max("version"))["m"] or 0) + 1
        offer = OfferVersion.objects.create(
            plan=plan, version=offer_version, price_cents=data["prices"][1], commitment_options=COMMITMENT_OPTIONS,
            shipping_cents=0, benefits=BENEFITS, terms=TERMS,
            internal_notes="Tabela dos três boxes (briefing de 01/12/2026). Aprovar e publicar no painel.",
        )
        OfferPrice.objects.bulk_create([OfferPrice(offer=offer, commitment_months=m, price_cents=v)
                                        for m, v in data["prices"].items()])
        comp_version = (plan.compositions.aggregate(m=Max("version"))["m"] or 0) + 1
        comp = CompositionVersion.objects.create(plan=plan, version=comp_version,
                                                 notes="Vagas de referência dos três boxes (01/12/2026).")
        for i, (label, slugs, qty) in enumerate(data["slots"], start=1):
            line = comp.lines.create(label=label, quantity=qty, sort=i)
            line.eligible_categories.set([cats[s] for s in slugs])
    return {"plans": plans, "categories": cats, "moved_products": moved}


class Command(BaseCommand):
    help = "Cria a estrutura dos três boxes (Happy, Essential, Care) uma única vez."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Aplica de novo mesmo se já aplicado.")

    @transaction.atomic
    def handle(self, *args, **options):
        mark = OperationalSetting.objects.filter(key=MARK).first()
        if mark and mark.value >= VERSION and not options["force"]:
            self.stdout.write("Três boxes já aplicados.")
            return
        result = apply_boxes()
        OperationalSetting.objects.update_or_create(
            key=MARK, defaults={"value": VERSION, "description": "Estrutura dos três boxes aplicada (não editar)."})
        self.stdout.write(self.style.SUCCESS(
            f"Três boxes aplicados. {result['moved_products']} produto(s) mudaram de categoria de kit. "
            "Ofertas e composições novas estão em rascunho: aprove e publique no painel."))
