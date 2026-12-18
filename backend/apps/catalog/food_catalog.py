"""Catálogo inicial de rações (PDR de 18/12/2026): 31 fórmulas e 38 pesos, todos em rascunho e sob demanda.

Só entra o que o PDR informa: marca, nome, código-base e pesos. Fase da vida, porte, raça, linha e sabor vêm do
próprio nome da fórmula (ex.: "Filhotes", "Mini", "Frango e Arroz"); o que o nome não diz fica vazio. Preço, custo,
fornecedor, EAN, peso bruto, medidas, composição e informações nutricionais NÃO são preenchidos: a publicação fica
bloqueada até a equipe completar (on_demand.publish_problems).

A importação é idempotente: roda de novo sem duplicar (o SKU é a chave) e nunca muda o que já foi editado.
"""

from __future__ import annotations

from django.db import transaction
from django.utils.text import slugify

from .models import SKU, Category, CommercialStatus, FoodDetails, Product, Purpose, SupplyMode

# (marca, nome da fórmula, código-base, pesos em gramas, linha, sabor, fases, portes, raça)
CATALOG: list[tuple] = [
    ("GoldeN", "Fórmula Adultos Pequeno Porte Frango e Arroz", "RAC-GOL-01", [3000], "Fórmula", "Frango e Arroz", ["adulto"], ["pequeno"], ""),
    ("GoldeN", "Fórmula Adultos Frango e Arroz", "RAC-GOL-02", [3000], "Fórmula", "Frango e Arroz", ["adulto"], [], ""),
    ("GoldeN", "Fórmula Filhotes Pequeno Porte Frango e Arroz", "RAC-GOL-03", [3000], "Fórmula", "Frango e Arroz", ["filhote"], ["pequeno"], ""),
    ("GoldeN", "Fórmula Sênior Pequeno Porte Frango e Arroz", "RAC-GOL-04", [3000], "Fórmula", "Frango e Arroz", ["senior"], ["pequeno"], ""),
    ("GoldeN", "Seleção Natural Adultos Pequeno Porte Frango e Arroz", "RAC-GOL-05", [3000], "Seleção Natural", "Frango e Arroz", ["adulto"], ["pequeno"], ""),
    ("GoldeN", "Duii Adultos Porte Grande", "RAC-GOL-06", [10100], "Duii", "", ["adulto"], ["grande"], ""),
    ("PremieR", "Fórmula Adultos Pequeno Porte Frango e Mandioca", "RAC-PRE-01", [2500], "Fórmula", "Frango e Mandioca", ["adulto"], ["pequeno"], ""),
    ("PremieR", "Fórmula Filhotes Pequeno Porte Frango e Mandioca", "RAC-PRE-02", [2500], "Fórmula", "Frango e Mandioca", ["filhote"], ["pequeno"], ""),
    ("PremieR", "Fórmula Adultos Pequeno Porte Carne e Batata-doce", "RAC-PRE-03", [2500], "Fórmula", "Carne e Batata-doce", ["adulto"], ["pequeno"], ""),
    ("PremieR", "Ambientes Internos Adultos Pequeno Porte Frango e Salmão", "RAC-PRE-04", [2500, 7500], "Ambientes Internos", "Frango e Salmão", ["adulto"], ["pequeno"], ""),
    ("PremieR", "Ambientes Internos Adultos Médio Porte Frango e Salmão", "RAC-PRE-05", [2500], "Ambientes Internos", "Frango e Salmão", ["adulto"], ["medio"], ""),
    ("PremieR", "Ambientes Internos Castrados Pequeno Porte", "RAC-PRE-06", [2500], "Ambientes Internos", "", [], ["pequeno"], ""),
    ("PremieR", "Ambientes Internos Sênior Pequeno Porte", "RAC-PRE-07", [2500], "Ambientes Internos", "", ["senior"], ["pequeno"], ""),
    ("PremieR", "Ambientes Internos Filhotes Pequeno Porte Frango e Salmão", "RAC-PRE-08", [2500, 7500], "Ambientes Internos", "Frango e Salmão", ["filhote"], ["pequeno"], ""),
    ("PremieR", "Raças Específicas Golden Retriever Filhotes", "RAC-PRE-09", [10100], "Raças Específicas", "", ["filhote"], [], "Golden Retriever"),
    ("Royal Canin", "Mini Adult", "RAC-RC-01", [2500, 7500], "", "", ["adulto"], ["mini"], ""),
    ("Royal Canin", "Mini Puppy", "RAC-RC-02", [2500, 7500], "", "", ["filhote"], ["mini"], ""),
    ("Royal Canin", "Medium Adult", "RAC-RC-03", [2500], "", "", ["adulto"], ["medio"], ""),
    ("Royal Canin", "Medium Puppy", "RAC-RC-04", [2500], "", "", ["filhote"], ["medio"], ""),
    ("Royal Canin", "Mini Indoor Adult", "RAC-RC-05", [2500, 7500], "", "", ["adulto"], ["mini"], ""),
    ("Royal Canin", "Mini Adult 8+", "RAC-RC-06", [2500, 7500], "", "", ["senior"], ["mini"], ""),
    ("Royal Canin", "Maxi Puppy", "RAC-RC-07", [4000], "", "", ["filhote"], ["grande"], ""),
    ("Royal Canin", "Maxi Dermacomfort", "RAC-RC-08", [10000], "", "", [], ["grande"], ""),
    ("N&D", "Ancestral Grain Adult Mini Frango e Romã", "RAC-ND-01", [2500], "Ancestral Grain", "Frango e Romã", ["adulto"], ["mini"], ""),
    ("N&D", "Ancestral Grain Adult Medium Frango e Romã", "RAC-ND-02", [2500, 10100], "Ancestral Grain", "Frango e Romã", ["adulto"], ["medio"], ""),
    ("N&D", "Ancestral Grain Puppy Mini Frango e Romã", "RAC-ND-03", [2500], "Ancestral Grain", "Frango e Romã", ["filhote"], ["mini"], ""),
    ("N&D", "Ancestral Grain Senior Mini Frango e Romã", "RAC-ND-04", [2500], "Ancestral Grain", "Frango e Romã", ["senior"], ["mini"], ""),
    ("N&D", "Ancestral Grain Adult Mini Cordeiro e Blueberry", "RAC-ND-05", [2500], "Ancestral Grain", "Cordeiro e Blueberry", ["adulto"], ["mini"], ""),
    ("N&D", "Ancestral Grain Adult Maxi Frango e Romã", "RAC-ND-06", [10100], "Ancestral Grain", "Frango e Romã", ["adulto"], ["grande"], ""),
    ("N&D", "Ancestral Grain Puppy Medium Frango e Romã", "RAC-ND-07", [10100], "Ancestral Grain", "Frango e Romã", ["filhote"], ["medio"], ""),
    ("N&D", "Ancestral Grain Puppy Maxi Frango e Romã", "RAC-ND-08", [10100], "Ancestral Grain", "Frango e Romã", ["filhote"], ["grande"], ""),
]

# Características que o próprio nome informa.
FEATURES_FROM_NAME = {"Castrados": "Castrados", "Ambientes Internos": "Ambientes internos", "Indoor": "Ambientes internos",
                      "Dermacomfort": "Pele sensível", "Ancestral Grain": "Grãos ancestrais"}


def weight_label(grams: int) -> str:
    """2500 → "2,5 kg"; 10100 → "10,1 kg"; 3000 → "3 kg"."""
    kg = grams / 1000
    text = f"{kg:.3f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") + " kg"


def dog_sizes(sizes: list[str]) -> list[str]:
    """Porte da ficha → porte do cadastro do cão (pequeno/médio/grande). Mini conta como pequeno; gigante, grande."""
    mapping = {"mini": "pequeno", "pequeno": "pequeno", "medio": "medio", "grande": "grande", "gigante": "grande"}
    return sorted({mapping[s] for s in sizes if s in mapping})


def sku_code(base: str, grams: int) -> str:
    return f"{base}-{grams}"


def food_category() -> Category:
    """Alimentos › Ração seca (a mesma da loja). Criada só se ainda não existir (banco novo)."""
    cat = Category.objects.filter(slug="racao-seca").first()
    if cat:
        return cat
    dept, _ = Category.objects.get_or_create(slug="alimentos", defaults={"name": "Alimentos"})
    return Category.objects.create(slug="racao-seca", name="Ração seca", parent=dept)


def _unique_slug(base: str) -> str:
    slug, i = base[:48] or "racao", 2
    while Product.objects.filter(slug=slug).exists():
        slug, i = f"{base[:44]}-{i}", i + 1
    return slug


@transaction.atomic
def import_initial_catalog(actor=None) -> dict:
    """Cria o que falta do catálogo inicial. Nada é publicado: produto inativo (rascunho), SKU sob demanda
    "aguardando confirmação do fornecedor", sem preço e sem custo."""
    from apps.core.services import audit

    category = food_category()
    created_products = created_skus = 0
    for brand, formula, base, weights, line, flavor, stages, sizes, breed in CATALOG:
        details = FoodDetails.objects.select_related("product").filter(source_code=base).first()
        product = details.product if details else None
        if product is None:
            name = f"{brand} {formula}"
            product = Product.objects.create(name=name, slug=_unique_slug(slugify(name)), category=category,
                                             brand=brand, is_active=False, is_recurring_food=True)
            features = sorted({v for k, v in FEATURES_FROM_NAME.items() if k in formula})
            FoodDetails.objects.create(product=product, line=line, flavor=flavor, life_stages=stages, sizes=sizes,
                                       breed=breed, features=features, source_code=base)
            created_products += 1
        for grams in weights:
            code = sku_code(base, grams)
            if SKU.objects.filter(code=code).exists():
                continue
            SKU.objects.create(product=product, code=code, variant_name=weight_label(grams),
                               unit_description="1 pacote", net_weight_g=grams,
                               supply_mode=SupplyMode.ON_DEMAND, commercial_status=CommercialStatus.AWAITING,
                               purpose=Purpose.STORE, suitable_sizes=dog_sizes(sizes))
            created_skus += 1
    result = {"products_created": created_products, "skus_created": created_skus,
              "products_total": len(CATALOG), "skus_total": sum(len(c[3]) for c in CATALOG)}
    if created_products or created_skus:
        audit(actor, "food_catalog_imported", category, changes=result)
    return result
