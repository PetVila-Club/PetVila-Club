"""Três boxes na curadoria: preço por modalidade, box congelado no ciclo, teto de custo, mordida, saúde."""

import pytest

from apps.catalog.models import SKU, Tag
from apps.core.exceptions import DomainError
from apps.curation import engine
from apps.curation import services as curation
from apps.plans.models import Plan
from apps.subscriptions.models import Cycle, Subscription

from .test_subscription_flow import contract, pay_first_cycle


@pytest.mark.parametrize("months,price", [(1, 22990), (3, 21990), (6, 20990), (12, 19990)])
def test_contract_uses_price_of_chosen_commitment(auth, tutor, months, price):
    response = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")], plan="care", commitment=months)
    assert response.status_code == 201, response.json()
    sub = Subscription.objects.get(pk=response.json()["subscriptions"][0]["id"])
    assert sub.price_cents == price
    assert sub.shipping_cents == 0  # frete grátis nos boxes


def _paid_cycle(auth, api, tutor, plan="care", dog="Thor"):
    payload = contract(auth(tutor), tutor, [tutor.dogs.get(name=dog)], plan=plan).json()["subscriptions"][0]
    pay_first_cycle(api, payload)
    return Cycle.objects.get(subscription_id=payload["id"])


def test_cycle_keeps_its_box_even_if_subscription_changes(auth, api, tutor):
    cycle = _paid_cycle(auth, api, tutor)
    assert cycle.plan.code == "care"
    Subscription.objects.filter(pk=cycle.subscription_id).update(plan=Plan.objects.get(code="happy"))
    kit = curation.generate_kit(cycle)
    assert kit.composition.plan.code == "care"
    assert {line.slot.composition.plan.code for line in kit.active_lines} == {"care"}


def test_cost_cap_prefers_cheaper_skus_and_blocks_approval_above_cap(auth, api, tutor, staff):
    care = Plan.objects.get(code="care")
    cycle = _paid_cycle(auth, api, tutor)
    care.max_cost_cents = 1  # teto impossível: força revisão
    care.save()
    kit = curation.generate_kit(cycle, regenerate=True)  # o pagamento já sugeriu um kit com o teto antigo
    assert any("teto interno" in r for r in kit.review_reasons)
    with pytest.raises(DomainError) as exc:
        curation.approve_kit(kit, actor=staff["curador"], note="ok")
    assert exc.value.code == "kit_over_cost_cap"
    curation.approve_kit(kit, actor=staff["gestor"], note="Custo aprovado pela gestão nesta edição")

    # Com teto folgado, o motor escolhe pela pontuação; com teto justo, troca por SKUs mais baratos.
    profile = {"size": "grande", "restrictions": [], "preferences": ["mastigacao-intensa"]}
    comp = care.current_composition()
    free = engine.suggest(profile=profile, composition=comp, kit_models=[], history_dog=set(), history_household=set(),
                          stock={s.pk: 50 for s in SKU.objects.all()}, max_cost_cents=None)
    tight = engine.suggest(profile=profile, composition=comp, kit_models=[], history_dog=set(), history_household=set(),
                           stock={s.pk: 50 for s in SKU.objects.all()}, max_cost_cents=free["cost_cents"] - 1)
    assert tight["cost_cents"] < free["cost_cents"]


def test_bite_intensity_and_health_conditions_are_respected(auth, api, tutor):
    thor = tutor.dogs.get(name="Thor")
    thor.bite_intensity = "forte"
    thor.save()
    thor.health_conditions.set([Tag.objects.get(code="problema-articular")])
    cycle = _paid_cycle(auth, api, tutor)
    kit = curation.generate_kit(cycle)
    chewers = [line.sku.product for line in kit.active_lines if line.slot.label == "Mordedor natural"]
    assert chewers and {p.category.slug for p in chewers} == {"mordedor-natural"}
    assert "mordedor-latex" not in {p.slug for p in chewers}  # látex é resistente e leve/moderada
    assert any("Condição de saúde declarada" in r for r in kit.review_reasons)
    assert kit.status == "needs_review"

    puppy_only = SKU.objects.get(product__slug="omega-3")
    puppy_only.suitable_life_stages = ["filhote"]
    assert engine.check_compatibility(puppy_only, {"size": "grande", "estimated_age_years": 5}).status == "blocked"
