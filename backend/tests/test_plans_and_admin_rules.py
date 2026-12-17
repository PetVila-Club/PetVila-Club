"""H02, COM-01/02, KIT-01/02/03, ADM-02."""

import pytest

from apps.catalog.models import Category
from apps.core.exceptions import DomainError
from apps.core.services import PermissionDeniedError
from apps.plans import services
from apps.plans.models import CompositionVersion, KitModel, OfferVersion, Plan


def test_offer_without_price_cannot_be_published(staff):
    offer = OfferVersion.objects.create(plan=Plan.objects.get(code="happy"), version=99, price_cents=None)
    with pytest.raises(DomainError):
        services.approve_offer(offer, staff["gestor"], "tentativa")
    with pytest.raises(DomainError):
        services.publish_offer(offer, staff["gestor"])

    # Toda modalidade oferecida precisa de preço próprio na tabela.
    partial = OfferVersion.objects.create(plan=Plan.objects.get(code="happy"), version=100, price_cents=16990,
                                          commitment_options=[1, 3, 6, 12])
    partial.prices.create(commitment_months=1, price_cents=16990)
    partial.prices.create(commitment_months=3, price_cents=15990)
    assert partial.price_for(6) == 16990  # sem linha, cai no preço de referência...
    partial.commitment_options = [1, 3, 6, 12, 24]
    partial.save()
    partial.price_cents = None
    with pytest.raises(DomainError):  # ...mas sem preço nenhum não aprova
        services.approve_offer(partial, staff["gestor"], "tentativa")


def test_public_plan_api_shows_three_boxes_with_price_table_and_no_internal_cost(api, seeded):
    plans = api.get("/api/v1/plans/").json()
    assert [p["code"] for p in plans] == ["happy", "essential", "care"]
    data = {p["code"]: p for p in plans}
    assert [p["tagline"] for p in plans] == ["Para brincar.", "Para a rotina.", "Para cuidar."]
    assert data["care"]["highlight"] is True and not data["happy"]["highlight"]
    table = {code: {row["commitment_months"]: row["price_cents"] for row in p["offer"]["prices"]} for code, p in data.items()}
    assert table == {
        "happy": {1: 16990, 3: 15990, 6: 14990, 12: 13990},
        "essential": {1: 19990, 3: 18990, 6: 17990, 12: 16990},
        "care": {1: 22990, 3: 21990, 6: 20990, 12: 19990},
    }
    assert data["care"]["offer"]["from_price_cents"] == 19990
    assert data["care"]["offer"]["shipping_cents"] == 0
    raw = api.get("/api/v1/plans/").content.decode()
    # Desde 17/12/2026 (Felipe) a loja mostra a quantidade de cada vaga; custo, teto e produtos seguem internos.
    for internal in ("max_cost", "cost_cents", "base_item_count", "internal_notes", "skus"):
        assert internal not in raw
    assert data["happy"]["composition"]["categories"] == ["Brinquedos", "Mordedor resistente"]
    assert data["essential"]["composition"]["categories"] == ["Higiene", "Complemento alimentar", "Mordedor"]
    assert data["care"]["composition"]["categories"] == ["Cuidado e bem-estar", "Mordedor natural", "Snacks naturais"]


def test_boxes_are_drafts_until_a_manager_publishes(db):
    from django.core.management import call_command

    call_command("seed_demo", verbosity=0)  # sem --demo-approve
    care = Plan.objects.get(code="care")
    assert care.current_offer() is None
    draft = care.offers.get(status="draft")
    assert draft.price_for(12) == 19990 and draft.price_for(1) == 22990
    assert care.compositions.get(status="draft").lines.count() == 3  # 3 vagas


def test_setup_boxes_runs_once_and_maps_legacy_categories(db):
    from django.core.management import call_command

    from apps.catalog.models import Product

    old = Category.objects.create(slug="brinquedo-recreativo", name="Brinquedos recreativos", is_kit_category=True)
    product = Product.objects.create(name="Bolinha antiga", slug="bolinha-antiga", category=old)
    # A migração de compras (0010) já cria a categoria; aqui ela volta a ser de kit, como numa base antiga.
    snacks, _ = Category.objects.update_or_create(slug="snack-convencional", defaults={
        "name": "Snacks convencionais", "is_kit_category": True})
    biscoito = Product.objects.create(name="Biscoito", slug="biscoito", category=snacks)
    call_command("setup_boxes", verbosity=0)
    call_command("setup_boxes", verbosity=0)
    product.refresh_from_db()
    old.refresh_from_db()
    biscoito.refresh_from_db()
    assert product.category.slug == "brinquedos" and product.category.parent is None  # departamento Brinquedos
    assert not old.is_kit_category
    # Snacks convencionais: fora dos boxes, na loja como Alimentos › Snacks.
    assert biscoito.category.path == "Alimentos › Snacks" and biscoito.category.visible_in_store
    assert not biscoito.category.box_plans_effective()
    assert OfferVersion.objects.filter(plan__code="care").count() == 1  # segunda execução não duplica


def test_unified_categories_migrate_a_production_like_base(db):
    """Base em produção (boxes v2): produto com categoria de box + menu vira uma categoria só, vagas e boxes juntos."""
    from django.core.management import call_command

    from apps.catalog.models import Product, StoreCategory
    from apps.catalog.store_tree import build_tree
    from apps.catalog.unify import DONE_KEY, REVIEW_KEY
    from apps.core.models import OperationalSetting
    from apps.core.services import get_setting
    from apps.plans.boxes import KIT_CATEGORIES
    from apps.plans.management.commands.setup_boxes import apply_boxes

    build_tree(StoreCategory)
    apply_boxes(first_run=True)  # estado de 13/12/2026: 7 categorias de box + menu separado
    OperationalSetting.objects.update_or_create(key="boxes_setup_version", defaults={"value": 2})
    OperationalSetting.objects.filter(key=DONE_KEY).delete()
    kit = {c.slug: c for c in Category.objects.filter(slug__in=[k[0] for k in KIT_CATEGORIES])}
    menu = {c.slug: c for c in StoreCategory.objects.all()}
    margin = kit["mordedor-resistente"]
    margin.margin_target_bp, margin.member_discount_bp, margin.sku_prefix = 4200, 800, "MDR"
    margin.save()
    nylon = Product.objects.create(name="Osso nylon", slug="osso-nylon", category=kit["mordedor-resistente"],
                                   store_category=menu["mordedor-nylon"])
    sem_menu = Product.objects.create(name="Kong", slug="kong", category=kit["mordedor-resistente"])
    shampoo = Product.objects.create(name="Shampoo", slug="shampoo", category=kit["higiene"],
                                     store_category=menu["banho"])
    molho = Product.objects.create(name="Molho", slug="molho", category=kit["complemento-alimentar"],
                                   store_category=menu["refeicao-natural"])  # menu sem box: não pode tirar do Essential
    escondido = Product.objects.create(name="Snack natural sem menu", slug="snack-nat", category=kit["snack-natural"])
    happy, essential, care = (Plan.objects.get(code=c) for c in ("happy", "essential", "care"))

    call_command("setup_boxes", verbosity=0)

    for p in (nylon, sem_menu, shampoo, escondido, molho):
        p.refresh_from_db()
    assert molho.category.path == "Alimentos › Complementos alimentares"
    assert nylon.category.path == "Mordedores › Mordedor de nylon"
    assert sem_menu.category.slug == "mordedor-borracha"  # primeira equivalente; vai para a revisão
    assert shampoo.category.path == "Higiene e cuidado › Banho"
    assert escondido.category.path == "Alimentos › Snacks naturais" and escondido.category.visible_in_store
    # regras e boxes passam para as subcategorias equivalentes
    nylon_cat = nylon.category
    assert nylon_cat.margin_target_bp == 4200 and nylon_cat.member_discount_bp == 800 and nylon_cat.sku_prefix == "MDR"
    assert {p.code for p in nylon_cat.box_plans.all()} == {"happy", "essential"} and nylon_cat.shared_between_boxes
    assert {p.code for p in shampoo.category.box_plans_effective()} == {"essential"}
    assert {p.code for p in Category.objects.get(slug="pelucia").box_plans_effective()} == {"happy"}
    assert {p.code for p in escondido.category.box_plans_effective()} == {"care"}
    # categorias de box antigas: arquivadas, não apagadas; vagas apontam para a árvore
    assert Category.objects.get(slug="mordedor-resistente").is_archived
    assert not Category.objects.filter(is_archived=True, box_plans__isnull=False).exists()
    comps = {p.code: p.current_composition() or p.compositions.latest("version") for p in (happy, essential, care)}
    for comp in comps.values():
        for line in comp.ordered_lines():
            assert line.categories() and all(not c.is_archived for c in line.categories())
    review = {r["product"] for r in get_setting(REVIEW_KEY)}
    assert {"Kong", "Molho"} <= review and "Osso nylon" not in review
    # composições continuam válidas
    from apps.plans.services import validate_composition

    for code, comp in comps.items():
        errors, _ = validate_composition(comp)
        assert errors == [], (code, errors)
    # roda uma vez só
    call_command("setup_boxes", "--force", verbosity=0)
    nylon.refresh_from_db()
    assert nylon.category.slug == "mordedor-nylon"


def test_support_role_cannot_publish_price(staff):
    offer = OfferVersion.objects.create(plan=Plan.objects.get(code="essential"), version=2, price_cents=17990)
    with pytest.raises(PermissionDeniedError):
        services.approve_offer(offer, staff["atendimento"], "não pode")


def test_new_offer_version_does_not_change_contracted_value(staff, tutor):
    care = Plan.objects.get(code="care")
    old = care.current_offer()
    new = OfferVersion.objects.create(plan=care, version=2, price_cents=21990, commitment_options=[3, 6, 12])
    services.approve_offer(new, staff["gestor"], "Reajuste aprovado em reunião")
    services.publish_offer(new, staff["gestor"])
    old.refresh_from_db()
    assert care.current_offer() == new
    assert old.valid_until is not None


def _draft(plan_code, quantities):
    plan = Plan.objects.get(code=plan_code)
    comp = services.clone_composition(plan.current_composition(), None)
    for label, qty in quantities.items():
        comp.lines.filter(label=label).update(quantity=qty)
    return comp


def test_invalid_compositions_are_not_approved(staff):
    negative = _draft("essential", {"Higiene": -1})
    errors, _ = services.validate_composition(negative)
    assert any("negativa" in e for e in errors)
    with pytest.raises(DomainError):
        services.approve_composition(negative, staff["curador"])

    empty_cat = Category.objects.create(slug="vazia", name="Categoria sem SKU", is_kit_category=True)
    no_candidates = _draft("essential", {})
    no_candidates.lines.create(category=empty_cat, quantity=1)
    errors, warnings = services.validate_composition(no_candidates)
    # Sem produto ainda: o box pode ir ao ar mostrando o que contempla; a curadoria pede revisão.
    assert not any("candidato" in e for e in errors)
    assert any("candidato" in w for w in warnings)
    assert any("elegíveis" in e for e in errors)  # categoria fora das elegíveis do box


def test_categories_do_not_overlap_between_boxes_and_originals_stay_out(staff):
    draft = _draft("essential", {})
    toys = Category.objects.get(slug="brinquedos")
    draft.plan.eligible_categories.add(toys)
    draft.lines.create(label="Brinquedo", category=toys, quantity=1)
    errors, _ = services.validate_composition(draft)
    assert any("pertence ao Vila Happy" in e for e in errors)
    toys.shared_between_boxes = True
    toys.save()
    errors, _ = services.validate_composition(draft)
    assert not any("pertence ao" in e for e in errors)

    # Mordedores são de propósito compartilhados: Essential e Care usam os naturais, Happy e Essential os resistentes.
    errors, _ = services.validate_composition(Plan.objects.get(code="essential").current_composition())
    assert errors == []

    originals = Category.objects.get(slug="originals")
    draft.plan.eligible_categories.add(originals)
    draft.lines.create(label="Surpresa", category=originals, quantity=1)
    errors, _ = services.validate_composition(draft)
    assert any("Originals" in e for e in errors)


def test_reference_quantities_change_without_public_promise_and_keep_history(staff):
    draft = _draft("essential", {"Higiene": 3})
    errors, _ = services.validate_composition(draft)
    assert errors == []
    services.approve_composition(draft, staff["curador"])
    previous = draft.plan.current_composition()
    services.publish_composition(draft, staff["gestor"])
    draft.refresh_from_db()
    assert draft.previous == previous
    assert draft.plan.current_composition() == draft
    assert previous.lines.get(label="Higiene").quantity == 1


def test_sixth_kit_model_is_blocked(seeded):
    care = Plan.objects.get(code="care")
    for i in range(3):
        KitModel.objects.create(plan=care, name=f"Extra {i}")
    assert care.kit_models.filter(status="active").count() == 5
    with pytest.raises(DomainError) as exc:
        services.check_kit_model_limit(care)
    assert "Limite de 5" in exc.value.message
    sixth = KitModel(plan=care, name="Sexto")
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        sixth.full_clean()


def test_published_composition_is_immutable_in_admin(admin_client, seeded):
    comp = CompositionVersion.objects.filter(status="published").first()
    response = admin_client.get(f"/painel/plans/compositionversion/{comp.pk}/change/")
    assert response.status_code == 200
    assert b'name="_save"' not in response.content


def test_originals_are_hidden_unsellable_and_out_of_curation_while_disabled(api, seeded):
    from apps.catalog.models import SKU
    from apps.core.models import OperationalSetting
    from apps.curation.engine import check_compatibility

    sku = SKU.objects.get(product__slug="bandana-originals")
    sku.sellable_in_store = True
    sku.save()
    plan = Plan.objects.get(code="care")
    plan.extras = [{"title": "PetVila Originals", "copy": "Acesso antecipado."}]
    plan.save()

    slugs = [p["slug"] for p in api.get("/api/v1/catalog/products/").json()]
    assert "bandana-originals" not in slugs
    assert api.get("/api/v1/catalog/products/bandana-originals/").status_code == 404
    assert "originals" not in [c["slug"] for c in api.get("/api/v1/catalog/categories/").json()]
    assert api.get("/api/v1/plans/care/").json()["extras"] == []
    assert not sku.is_sellable()
    assert check_compatibility(sku, {"size": "pequeno"}).status == "blocked"

    # Reativação futura: a mesma estrutura volta a funcionar só ligando a chave no painel.
    OperationalSetting.objects.update_or_create(key="originals_enabled", defaults={"value": True})
    assert sku.is_sellable()
    assert check_compatibility(sku, {"size": "pequeno"}).status == "ok"
    assert api.get("/api/v1/plans/care/").json()["extras"][0]["title"] == "PetVila Originals"


def test_public_composition_hides_originals_slot_while_disabled(api, seeded):
    """Composição antiga ainda publicada com vaga de Originals não pode mostrar a vaga ao cliente."""
    from django.utils import timezone

    from apps.plans.models import CompositionLine

    plan = Plan.objects.get(code="care")
    originals, _ = Category.objects.get_or_create(slug="originals", defaults={"name": "Surpresa PetVila Originals",
                                                                               "is_kit_category": True})
    snack = Category.objects.get(slug="snack-natural")
    comp = CompositionVersion.objects.create(plan=plan, version=99, status=CompositionVersion.Status.PUBLISHED,
                                             valid_from=timezone.now())
    CompositionLine.objects.create(composition=comp, category=snack, quantity=2, sort=1)
    CompositionLine.objects.create(composition=comp, category=originals, quantity=1, sort=2)

    categories = api.get("/api/v1/plans/care/").json()["composition"]["categories"]
    assert "Surpresa PetVila Originals" not in categories
    assert snack.name in categories


def test_box_without_products_yet_can_publish_and_shows_its_contents(api, staff):
    """Antes do estoque físico, o box vai ao ar mostrando o que contempla; a vaga vazia só gera aviso."""
    plan = Plan.objects.get(code="essential")
    empty_cat = Category.objects.create(slug="higiene-nova", name="Higiene nova sem produto", is_kit_category=True)
    plan.eligible_categories.add(empty_cat)
    comp = _draft("essential", {})
    comp.lines.create(label="Higiene nova", category=empty_cat, quantity=1, sort=99)

    services.approve_composition(comp, staff["curador"])
    services.publish_composition(comp, staff["gestor"])

    assert "Higiene nova" in api.get("/api/v1/plans/essential/").json()["composition"]["categories"]
