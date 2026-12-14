"""
Dados de demonstração para homologação local. Idempotente.

Importante (COM-01): o preço do Essential continua pendente e o R$ 209,90 do Care é
referência de trabalho não oficial. Só com --demo-approve a oferta do Care é aprovada e
publicada, registrando que se trata de aprovação de ambiente local.
"""

from datetime import date, timedelta

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import Address, User
from apps.catalog.models import SKU, Category, Product, StoreCategory, Tag
from apps.catalog.unify import unify_categories
from apps.catalog.store_tree import FOOD_SECTIONS, build_tree
from apps.core.models import OperationalSetting
from apps.core.services import Roles
from apps.inventory import services as stock
from apps.inventory.models import StockLevel
from apps.pets.models import Dog
from apps.plans import services as plan_services
from apps.plans.models import CompositionVersion, KitModel, OfferVersion, Plan

# Categorias de kit vêm de apps/plans/boxes.py (setup_boxes). Aqui só as que não entram em box.
ORIGINALS_CATEGORY = ("originals", "Surpresa PetVila Originals", 90)  # suspensa: preservada, fora dos boxes
STORE_ONLY = [("snack-convencional", "Snacks convencionais (fora dos boxes)", 50), ("racao", "Ração", 80), ("passeio", "Passeio", 81), ("loja", "Só loja (fora dos kits)", 82)]

TAGS = [
    ("frango", "Frango", "ingredient"), ("carne-bovina", "Carne bovina", "ingredient"), ("peixe", "Peixe", "ingredient"),
    ("cordeiro", "Cordeiro", "ingredient"), ("cereais", "Cereais", "ingredient"), ("soja", "Soja", "ingredient"),
    ("corante", "Corante artificial", "ingredient"), ("batata-doce", "Batata-doce", "ingredient"),
    ("latex", "Látex", "material"), ("borracha-natural", "Borracha natural", "material"), ("algodao", "Algodão", "material"),
    ("nylon", "Nylon", "material"), ("pelucia", "Pelúcia", "material"),
    ("mastigacao-intensa", "Mastigação intensa", "feature"), ("sem-perfume", "Sem perfume", "feature"),
    ("alergia-pele", "Alergia de pele", "health"), ("problema-articular", "Problema articular", "health"),
]

# Indicação de mordida por produto (vazio = qualquer). Usada pela curadoria junto com porte e fase de vida.
BITE_OF = {
    "pelucia-patinha": ["leve"], "mordedor-latex": ["leve", "moderada"], "biobone-p": ["moderada", "forte"],
    "biobone-g": ["moderada", "forte"], "mordedor-nylon-osso": ["forte"], "traqueia-bovina": ["moderada", "forte"],
}

ALL = ["pequeno", "medio", "grande"]
FOOD_DRY = ("snack-convencional", "snack-natural", "complemento-alimentar", "mordedor-natural", "racao")
WET = ("refeicao-frango", "refeicao-carne", "refeicao-peixe", "molho-frango")
PRODUCTS = [
    # (categoria, nome, slug, preço, assinante, custo, tags, portes, completo, recorrente)
    # Vila Happy: brinquedos e mordedores resistentes
    ("brinquedos", "Bolinha Vila de borracha natural", "bolinha-vila", 3990, 3590, 1400, ["borracha-natural"], ALL, True, False),
    ("brinquedos", "Corda de algodão trançada", "corda-algodao", 3490, 3190, 1100, ["algodao"], ["medio", "grande"], True, False),
    ("brinquedos", "Pelúcia Patinha", "pelucia-patinha", 4490, 3990, 1600, ["pelucia"], ["pequeno", "medio"], True, False),
    ("brinquedos", "Tapete de farejar", "tapete-farejar", 6990, 6290, 2600, ["algodao"], ALL, True, False),
    ("brinquedos", "Bola recheável de petiscos", "bola-recheavel", 4290, 3890, 1500, ["borracha-natural"], ALL, True, False),
    ("brinquedos", "Mordedor recheável Vila", "mordedor-recheavel-vila", 5490, 4990, 2000, ["borracha-natural"], ALL, True, False),
    ("brinquedos", "Quebra-cabeça de petiscos", "quebra-cabeca", 5990, 5390, 1900, [], ALL, True, False),
    ("brinquedos", "Bola de farejar de feltro", "bola-farejar", 3990, 3590, 1200, ["algodao"], ALL, True, False),
    # Fora dos boxes (só loja)
    ("snack-convencional", "Biscoito de frango", "biscoito-frango", 1990, 1790, 600, ["frango", "cereais"], ALL, True, False),
    ("snack-convencional", "Biscoito de carne", "biscoito-carne", 1990, 1790, 600, ["carne-bovina", "cereais"], ALL, True, False),
    ("snack-convencional", "Palitinho de cordeiro", "palitinho-cordeiro", 2290, 2090, 750, ["cordeiro"], ALL, True, False),
    ("snack-convencional", "Cookie de batata-doce", "cookie-batata-doce", 1890, 1690, 550, ["batata-doce"], ALL, True, False),
    ("snack-convencional", "Snack colorido (sem cadastro completo)", "snack-colorido", 1590, None, 400, ["corante"], [], False, False),
    ("complemento-alimentar", "Refeição Natural Frango e Legumes 300 g", "refeicao-frango", 2490, 2290, 900, ["frango"], ALL, True, False),
    ("complemento-alimentar", "Refeição Natural Carne e Abóbora 300 g", "refeicao-carne", 2590, 2390, 950, ["carne-bovina"], ALL, True, False),
    ("complemento-alimentar", "Refeição Natural Peixe e Batata-doce 300 g", "refeicao-peixe", 2790, 2490, 1050, ["peixe", "batata-doce"], ALL, True, False),
    ("higiene", "Lenço umedecido sem perfume", "lenco-umedecido", 1990, 1790, 600, ["sem-perfume"], ALL, True, False),
    ("higiene", "Shampoo neutro 250 ml", "shampoo-neutro", 3490, 3090, 1200, ["sem-perfume"], ALL, True, False),
    ("higiene", "Escova dental com dedeira", "escova-dental", 2290, 1990, 700, ["nylon"], ALL, True, False),
    ("higiene", "Hidratante de patas e focinho", "hidratante-patas", 3290, 2990, 1100, ["sem-perfume"], ALL, True, False),
    ("higiene", "Saquinhos biodegradáveis (4 rolos)", "saquinhos", 1690, 1490, 450, [], ALL, True, False),
    # Vila Essential e Vila Care: mordedores
    ("mordedor-natural", "BioBone mordedor natural P", "biobone-p", 3290, 2990, 1300, ["mastigacao-intensa"], ["pequeno"], True, False),
    ("mordedor-natural", "BioBone mordedor natural G", "biobone-g", 4290, 3890, 1700, ["mastigacao-intensa"], ["medio", "grande"], True, False),
    ("mordedor-resistente", "Mordedor de látex Cenoura", "mordedor-latex", 2990, 2690, 900, ["latex"], ALL, True, False),
    ("mordedor-resistente", "Mordedor de nylon Osso", "mordedor-nylon-osso", 3990, 3590, 1400, ["nylon", "mastigacao-intensa"], ["medio", "grande"], True, False),
    ("mordedor-natural", "Traqueia bovina desidratada", "traqueia-bovina", 2890, 2590, 1000, ["carne-bovina"], ["medio", "grande"], True, False),
    ("snack-natural", "Chips de peixe desidratado", "chips-peixe", 2790, 2490, 1000, ["peixe"], ALL, True, False),
    ("snack-natural", "Fatias de batata-doce", "fatias-batata-doce", 2490, 2190, 800, ["batata-doce"], ALL, True, False),
    ("snack-natural", "Orelha bovina desidratada", "orelha-bovina", 2990, 2690, 1100, ["carne-bovina"], ["medio", "grande"], True, False),
    ("snack-natural", "Petisco de fígado (sem cadastro completo)", "petisco-figado", 2290, None, 700, [], [], False, False),
    ("snack-natural", "Snack funcional articulações de frango", "snack-articulacoes", 3290, 2990, 1100, ["frango"], ALL, True, False),
    ("snack-natural", "Snack funcional pele e pelo de peixe", "snack-pele-pelo", 3290, 2990, 1100, ["peixe"], ALL, True, False),
    ("complemento-alimentar", "Complemento ômega 3 em pó", "omega-3", 4990, 4490, 1500, ["peixe"], ALL, True, False),
    ("complemento-alimentar", "Complemento probiótico", "probiotico", 4490, 3990, 1400, [], ALL, True, False),
    ("complemento-alimentar", "Molho natural de frango 200 ml", "molho-frango", 1990, 1790, 650, ["frango"], ALL, True, False),
    ("cuidado-bem-estar", "Condicionador de pelos 250 ml", "condicionador-pelos", 3690, 3290, 1250, ["sem-perfume"], ALL, True, False),
    ("cuidado-bem-estar", "Spray desembaraçante de pelos", "spray-desembaracante", 3290, 2990, 1100, ["sem-perfume"], ALL, True, False),
    # Originals: suspensos, preservados para o futuro
    ("originals", "Bandana PetVila Originals", "bandana-originals", 4990, 4490, 1500, ["algodao"], ALL, True, False),
    ("originals", "Pote de petiscos PetVila Originals", "pote-originals", 5990, 5390, 2100, [], ALL, True, False),
    # Só loja
    ("racao", "Ração Natural Adulto Frango 2 kg", "racao-adulto-frango", 11990, 10990, 6500, ["frango", "cereais"], ALL, True, True),
    ("racao", "Ração Natural Adulto Cordeiro 2 kg", "racao-adulto-cordeiro", 12990, 11990, 7000, ["cordeiro"], ALL, True, True),
    ("racao", "Ração úmida Natural Frango 400 g", "racao-umida-frango", 1490, 1290, 600, ["frango"], ALL, True, False),
    ("passeio", "Guia de algodão 1,5 m", "guia-algodao", 6990, 6290, 2500, ["algodao"], ALL, True, False),
    ("cuidado-bem-estar", "Escova de pelos macia", "escova-pelos", 3990, 3590, 1300, [], ALL, True, False),
    ("loja", "Comedouro de cerâmica", "comedouro-ceramica", 7990, 7190, 3000, [], ALL, True, False),
]

# Produto -> categoria da loja (menu). Ver apps/catalog/store_tree.py.
STORE_OF = {
    "bolinha-vila": "pegar-e-buscar", "corda-algodao": "mordedor-corda", "pelucia-patinha": "pelucia",
    "mordedor-latex": "mordedor-borracha", "biobone-p": "mordedor-natural", "biobone-g": "mordedor-natural",
    "biscoito-frango": "snacks", "biscoito-carne": "snacks", "palitinho-cordeiro": "snacks",
    "cookie-batata-doce": "snacks", "snack-colorido": "snacks", "chips-peixe": "snacks-naturais",
    "fatias-batata-doce": "snacks-naturais", "orelha-bovina": "snacks-naturais", "refeicao-frango": "refeicao-natural",
    "refeicao-carne": "refeicao-natural", "refeicao-peixe": "refeicao-natural", "lenco-umedecido": "higiene-ambiente",
    "shampoo-neutro": "banho", "escova-dental": "higiene-bucal", "saquinhos": "higiene-ambiente",
    "racao-adulto-frango": "racao-seca", "racao-adulto-cordeiro": "racao-seca", "guia-algodao": "passeio",
    "mordedor-nylon-osso": "mordedor-nylon", "mordedor-recheavel-vila": "mordedor-recheavel",
    "tapete-farejar": "brinquedo-interativo", "bola-recheavel": "brinquedo-recheavel",
    "racao-umida-frango": "racao-umida", "escova-pelos": "escovacao", "hidratante-patas": "patas-e-focinho",
    "comedouro-ceramica": "comedouros", "quebra-cabeca": "brinquedo-interativo", "bola-farejar": "brinquedo-interativo",
    "traqueia-bovina": "mordedor-natural", "petisco-figado": "snacks-naturais", "snack-articulacoes": "snacks-naturais",
    "snack-pele-pelo": "snacks-naturais", "omega-3": "snacks-naturais", "probiotico": "snacks-naturais",
    "molho-frango": "refeicao-natural", "condicionador-pelos": "banho", "spray-desembaracante": "escovacao",
}

DEMO_PASSWORD = "petvila123"


class Command(BaseCommand):
    help = "Popula dados de demonstração (catálogo, planos, composições, usuários de teste)."

    def add_arguments(self, parser):
        parser.add_argument("--demo-approve", action="store_true",
                            help="Aprova e publica ofertas e composições dos três boxes (somente ambiente local).")
        parser.add_argument("--no-users", action="store_true", help="Não cria usuários de demonstração.")

    @transaction.atomic
    def handle(self, *args, **options):
        call_command("bootstrap", verbosity=0)
        call_command("setup_boxes", verbosity=0)
        categories = self.seed_categories()
        tags = {code: Tag.objects.update_or_create(code=code, defaults={"name": name, "kind": kind})[0] for code, name, kind in TAGS}
        self.seed_products(categories, tags)
        # Os produtos de demonstração nascem no formato antigo (categoria de box + menu) e passam pela mesma
        # migração da produção para a categoria única.
        unify_categories(force=True)
        admin = self.seed_users(options["no_users"])
        plans = self.seed_plans(admin, categories)
        self.seed_offers(plans, admin, options["demo_approve"])
        # Frete de reserva da demonstração (o Melhor Envio fica desligado fora da produção).
        for key, value in (("shipping_reserve_price_cents", 1490), ("shipping_reserve_eta_days", 2)):
            OperationalSetting.objects.update_or_create(key=key, defaults={"value": value})
        if not options["no_users"]:
            self.seed_tutor(tags)
        self.stdout.write(self.style.SUCCESS("Dados de demonstração prontos."))

    def seed_categories(self):
        result = {c.slug: c for c in Category.objects.all()}
        slug, name, sort = ORIGINALS_CATEGORY
        result[slug], _ = Category.objects.update_or_create(
            slug=slug, defaults={"name": name, "is_kit_category": True, "sort": sort, "show_in_store": False})
        for slug, name, sort in STORE_ONLY:
            result[slug], _ = Category.objects.update_or_create(slug=slug, defaults={"name": name, "sort": sort})
        return result

    def seed_products(self, categories, tags):
        build_tree(StoreCategory)
        store = {c.slug: c for c in StoreCategory.objects.all()}
        for i, (cat, name, slug, price, member, cost, tag_codes, sizes, complete, recurring) in enumerate(PRODUCTS, start=1):
            product, _ = Product.objects.update_or_create(
                slug=slug,
                defaults={
                    "name": name, "category": categories[cat], "is_recurring_food": recurring or STORE_OF.get(slug) in FOOD_SECTIONS,
                    "store_category": store.get(STORE_OF.get(slug, "")),
                    "is_originals": cat == "originals",
                    "short_description": f"{categories[cat].name} escolhido pela curadoria PetVila.",
                    "description": f"{name}. Selecionado pela curadoria PetVila para a rotina com o seu cão. "
                                   "Confira composição e indicações de porte antes de oferecer.",
                    "conservation": "Conservar em local seco e arejado, ao abrigo da luz." if cat in FOOD_DRY
                    else ("Manter refrigerado após aberto e consumir em até 3 dias." if slug in WET else ""),
                },
            )
            sku, created = SKU.objects.update_or_create(
                code=f"PV-{i:03d}",
                defaults={
                    "product": product, "price_cents": price, "member_price_cents": member, "cost_cents": cost,
                    "weight_g": 400, "net_weight_g": 300, "length_cm": 20, "width_cm": 12, "height_cm": 8,
                    "suitable_sizes": sizes, "attributes_complete": complete, "suitable_bite": BITE_OF.get(slug, []),
                    "tracks_lots": cat in FOOD_DRY,
                    "sellable_in_store": cat != "originals",
                    "variant_name": "2 kg" if slug.startswith("racao-adulto") else "",
                },
            )
            sku.contains.set([tags[c] for c in tag_codes])
            StockLevel.objects.get_or_create(sku=sku)
            if created:
                qty = 3 if slug == "pelucia-patinha" else 60
                lot = f"L{date.today():%y%m}-{i:03d}" if sku.tracks_lots else ""
                stock.receive(sku, qty, lot_code=lot, expires_on=date.today() + timedelta(days=240) if lot else None,
                              reason="Estoque inicial de demonstração", key=f"seed:{sku.code}")

    def seed_users(self, skip):
        admin = User.objects.filter(email="admin@petvila.local").first()
        if admin is None:
            admin = User.objects.create_superuser("admin@petvila.local", DEMO_PASSWORD, full_name="Gestão PetVila")
        if not skip:
            for role in Roles.ALL:
                email = f"{role}@petvila.local"
                user = User.objects.filter(email=email).first()
                if user is None:
                    user = User.objects.create_user(email, DEMO_PASSWORD, full_name=f"Equipe {role.title()}", is_staff=True)
                user.groups.add(Group.objects.get(name=role))
        return admin

    def seed_plans(self, admin, categories):
        plans = {p.code: p for p in Plan.objects.filter(code__in=["happy", "essential", "care"])}
        for plan in plans.values():
            if not plan.kit_models.exists():
                KitModel.objects.create(plan=plan, name="Clássico", description="Seleção equilibrada da curadoria.")
        care = plans["care"]
        if not care.kit_models.filter(name="Natural").exists():
            natural = KitModel.objects.create(plan=care, name="Natural", description="Prioriza mastigáveis e snacks naturais.")
            natural.skus.set(SKU.objects.filter(product__slug__in=["traqueia-bovina", "biobone-p", "fatias-batata-doce",
                                                                   "chips-peixe", "orelha-bovina"]))
        return plans

    def seed_offers(self, plans, admin, demo_approve):
        """As ofertas e composições dos boxes nascem em rascunho (setup_boxes). Só a homologação local publica."""
        if not demo_approve:
            return
        for plan in plans.values():
            offer = plan.offers.filter(status=OfferVersion.Status.DRAFT).order_by("-version").first()
            if offer is not None and offer.price_cents:
                plan_services.approve_offer(offer, admin, "Aprovação de homologação LOCAL (dados de demonstração).")
                plan_services.publish_offer(offer, admin)
            comp = plan.compositions.filter(status=CompositionVersion.Status.DRAFT).order_by("-version").first()
            if comp is not None:
                plan_services.approve_composition(comp, admin)
                plan_services.publish_composition(comp, admin)
        self.stdout.write(self.style.WARNING("Ofertas e composições dos boxes publicadas apenas para homologação local."))

    def seed_tutor(self, tags):
        tutor = User.objects.filter(email="tutor@petvila.local").first()
        if tutor is None:
            tutor = User.objects.create_user("tutor@petvila.local", DEMO_PASSWORD, full_name="Ana Tutora", cpf="52998224725",
                                             phone="11999990000", terms_version="2026-11-01")
            Address.objects.create(user=tutor, label="Casa", recipient="Ana Tutora", cep="01310100",
                                   street="Avenida Paulista", number="1000", district="Bela Vista", city="São Paulo",
                                   state="SP", is_default=True)
        if not tutor.dogs.exists():
            pacoca = Dog.objects.create(tutor=tutor, name="Paçoca", size="pequeno", weight_kg=7.5, estimated_age_years=3,
                                        breed="SRD")
            pacoca.restrictions.set([tags["frango"]])
            pacoca.preferences.set([tags["batata-doce"]])
            pacoca.snapshot_version()
            thor = Dog.objects.create(tutor=tutor, name="Thor", size="grande", weight_kg=32, estimated_age_years=5,
                                      breed="Labrador")
            thor.restrictions.set([tags["latex"]])
            thor.preferences.set([tags["carne-bovina"], tags["mastigacao-intensa"]])
            thor.snapshot_version()
