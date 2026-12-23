"""Curadoria do ciclo (CUR-02/04, KIT-04, PET-04)."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.catalog.models import BOX_PURPOSES, SKU, Category
from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import Roles, audit, get_setting, has_role, raise_alert, require_role
from apps.inventory import services as stock
from apps.inventory.models import StockLevel
from apps.plans.models import KitModel
from apps.subscriptions.models import Cycle, Subscription

from . import engine, value_fill
from .models import CycleKit, KitLine


def _history(cycle: Cycle) -> tuple[set[int], set[int]]:
    """SKUs entregues ao cão e à casa nos últimos N ciclos (janela configurável)."""
    window = int(get_setting("variety_window_cycles"))
    dog = cycle.subscription.dog
    previous = (
        CycleKit.objects.filter(dog=dog, status=CycleKit.Status.CLOSED).exclude(cycle=cycle).order_by("-closed_at")[:window]
    )
    dog_skus = set(KitLine.objects.filter(kit__in=list(previous), status=KitLine.Status.ACTIVE).values_list("sku_id", flat=True))
    house = (
        CycleKit.objects.filter(dog__tutor=dog.tutor, status=CycleKit.Status.CLOSED).exclude(dog=dog).order_by("-closed_at")[:window * 3]
    )
    house_skus = set(KitLine.objects.filter(kit__in=list(house), status=KitLine.Status.ACTIVE).values_list("sku_id", flat=True))
    return dog_skus, house_skus


def _stock_map() -> dict[int, int]:
    return {lvl.sku_id: lvl.available for lvl in StockLevel.objects.all()}


@transaction.atomic
def generate_kit(cycle: Cycle, *, actor=None, regenerate: bool = False) -> CycleKit:
    cycle = Cycle.objects.select_for_update(of=("self",)).select_related("subscription__plan", "subscription__dog", "plan").get(pk=cycle.pk)
    sub = cycle.subscription
    plan = cycle.plan or sub.plan  # o box do ciclo; uma troca de box agendada não muda ciclo já criado
    if sub.kind != Subscription.Kind.KIT:
        raise DomainError("Ciclos de ração não passam por curadoria de kit.")
    if cycle.paid_at is None:
        raise DomainError("Ciclo sem pagamento confirmado não entra em curadoria.", code="cycle_not_paid")
    existing = CycleKit.objects.filter(cycle=cycle).first()
    if existing and not regenerate:
        return existing
    if cycle.status == Cycle.Status.CANCELED:
        raise DomainError("Este ciclo foi cancelado e não gera novo kit.", code="cycle_canceled")
    if existing and existing.status in (CycleKit.Status.APPROVED, CycleKit.Status.CLOSED):
        raise DomainError("Kit já aprovado ou fechado não é reprocessado automaticamente.")

    dog = sub.dog
    profile_version = dog.snapshot_version()
    profile = profile_version.data
    composition = plan.current_composition(at=timezone.now())
    if composition is None:
        raise_alert(OperationalAlert.Kind.CURATION, f"{plan.name} sem composição publicada", obj=plan,
                    dedupe_key=f"no-composition:{plan.pk}")
        raise DomainError(f"{plan.name} não tem composição publicada.")
    models = list(KitModel.objects.filter(plan=plan, status=KitModel.Status.ACTIVE))
    dog_hist, house_hist = _history(cycle)
    from apps.backoffice.box_price_rule import fill_limits

    result = engine.suggest(profile=profile, composition=composition, kit_models=models, history_dog=dog_hist,
                            history_household=house_hist, stock=_stock_map(), max_cost_cents=plan.max_cost_cents,
                            limits=fill_limits(plan))

    review = list(result["review"])
    missing = dog.missing_required_fields()
    if missing:
        review.insert(0, engine.incomplete_dog_reason(missing))

    if existing:
        before = [(line.sku.code, line.quantity) for line in existing.lines.all()]
        existing.lines.all().delete()
        kit = existing
        audit(actor, "kit_regenerated", kit, changes={"before": before})
    else:
        kit = CycleKit(cycle=cycle, dog=dog)
    kit.profile_version = profile_version
    kit.composition = composition
    kit.kit_model_id = result["chosen_model_id"]
    kit.box_template = None  # sugestão nova: o modelo aplicado antes não vale mais
    kit.engine_version = result["engine_version"]
    kit.trace = result
    kit.review_reasons = review
    kit.group_key = engine.group_key(plan.code, profile)
    kit.status = CycleKit.Status.NEEDS_REVIEW if review else CycleKit.Status.SUGGESTED
    kit.save()

    slots = {line.pk: line for line in composition.ordered_lines()}
    for cat in result["categories"]:
        for sku_id, qty in cat["lines"]:
            sku = SKU.objects.select_related("product").get(pk=sku_id)
            KitLine.objects.create(kit=kit, category_id=sku.product.category_id, slot=slots.get(cat["slot_id"]), sku=sku,
                                   quantity=qty, unit_cost_cents=sku.cost_cents)
    if cycle.status == Cycle.Status.PAID:
        cycle.status = Cycle.Status.CURATION
        cycle.save(update_fields=["status", "updated_at"])
    return kit


def generate_pending_kits(actor=None) -> dict:
    created, failed = 0, []
    for cycle in Cycle.objects.filter(status=Cycle.Status.PAID, subscription__kind=Subscription.Kind.KIT, kit__isnull=True):
        try:
            generate_kit(cycle, actor=actor)
            created += 1
        except DomainError as exc:
            failed.append(f"{cycle.code}: {exc.message}")
    return {"created": created, "failed": failed}


def _slot_categories(line) -> set[int]:
    if line.slot_id:
        return line.slot.matching_category_ids()
    return {line.category_id}


def kit_cost_cents(kit: CycleKit) -> int:
    return sum(line.unit_cost_cents * line.quantity for line in kit.active_lines)


def kit_plan(kit: CycleKit):
    return kit.cycle.plan or kit.cycle.subscription.plan


def by_value(kit: CycleKit) -> bool:
    """Kit montado pelo valor na loja? Vale a regra do dia em que ele foi sugerido, não a de hoje."""
    return (kit.trace or {}).get("mode") == "value"


def kit_value(kit: CycleKit, *, lines=None, limits_by_plan: dict | None = None) -> dict:
    """Quanto os itens do kit custam avulso na loja e quanto o box precisa valer (preço do Mensal publicado).

    Kit fechado usa os preços e a meta da época; os demais, os de hoje. `lines` e `limits_by_plan` evitam repetir
    consultas em listas."""
    closed = kit.status == CycleKit.Status.CLOSED
    total = 0
    for line in lines if lines is not None else kit.active_lines.select_related("sku"):
        unit = (line.unit_public_cents or 0) if closed and line.prices_frozen_at else value_fill.sku_price(line.sku)
        total += unit * line.quantity
    target = None
    if by_value(kit):
        from apps.backoffice.box_price_rule import fill_limits

        limits, plan = None, kit_plan(kit)
        if not closed:
            cache = limits_by_plan if limits_by_plan is not None else {}
            if plan.pk not in cache:
                cache[plan.pk] = fill_limits(plan)
            limits = cache[plan.pk]
        target = limits.target_cents if limits else (kit.trace.get("value") or {}).get("target_cents")
    return {"value_cents": total, "target_cents": target,
            "missing_cents": max(0, target - total) if target is not None else None}


def refresh_value_review(kit: CycleKit) -> None:
    """Depois de trocar, incluir ou tirar item: atualiza o aviso de valor na loja e a situação do kit em sugestão."""
    if not by_value(kit) or kit.status not in (CycleKit.Status.SUGGESTED, CycleKit.Status.NEEDS_REVIEW):
        return
    value = kit_value(kit)
    reasons = [r for r in kit.review_reasons if not r.startswith(value_fill.REASON_PREFIX)]
    if value["missing_cents"]:
        reasons.append(value_fill.short_reason(value["value_cents"], value["target_cents"]))
    kit.review_reasons = reasons
    kit.status = CycleKit.Status.NEEDS_REVIEW if reasons else CycleKit.Status.SUGGESTED
    kit.save(update_fields=["review_reasons", "status", "updated_at"])


def validate_kit(kit: CycleKit) -> list[str]:
    errors = []
    missing = kit.dog.missing_required_fields()
    if missing:
        errors.append("Cadastro do cão incompleto: " + ", ".join(missing))
    profile = kit.profile_version.data
    lines = list(kit.active_lines.select_related("sku__product", "category", "slot__category"))
    for line in lines:
        compat = engine.check_compatibility(line.sku, profile)
        if compat.status == "blocked":
            errors.append(f"{line.sku.display_name}: incompatível ({compat.reason}).")
        elif compat.status == "unknown":
            errors.append(f"{line.sku.display_name}: {compat.reason}. Trate o cadastro antes de aprovar.")
        if line.sku.product.category_id not in _slot_categories(line):
            where = line.slot.display_name if line.slot_id else line.category.name
            errors.append(f"{line.sku.display_name} não pertence a {where}.")
    for comp_line in kit.composition.ordered_lines():
        got = sum(line.quantity for line in lines
                  if line.slot_id == comp_line.pk or (line.slot_id is None and comp_line.category_id
                                                       and line.category_id == comp_line.category_id))
        if by_value(kit):
            if got < 1 and comp_line.quantity > 0:
                errors.append(f"{comp_line.display_name}: a caixa precisa de pelo menos um item desta vaga.")
        elif got != comp_line.quantity:
            errors.append(f"{comp_line.display_name}: {got} de {comp_line.quantity} unidade(s). Nenhuma redução pode ser silenciosa.")
    return errors


@transaction.atomic
def approve_kit(kit: CycleKit, *, actor, note: str = "") -> CycleKit:
    require_role(actor, Roles.CURADOR, Roles.GESTOR)
    kit = CycleKit.objects.select_for_update().get(pk=kit.pk)
    if kit.status not in (CycleKit.Status.SUGGESTED, CycleKit.Status.NEEDS_REVIEW):
        raise DomainError("Este kit não está aguardando aprovação.")
    if kit.cycle.paid_at is None:
        raise DomainError("Ciclo sem pagamento confirmado.")
    errors = validate_kit(kit)
    if errors:
        raise DomainError("Aprovação bloqueada: " + " ".join(errors), code="kit_invalid")
    if kit.status == CycleKit.Status.NEEDS_REVIEW and not note.strip():
        raise DomainError("Kit com exceção exige justificativa na aprovação.")
    value = kit_value(kit)
    if value["missing_cents"] and not note.strip():
        raise DomainError(value_fill.short_reason(value["value_cents"], value["target_cents"])
                          + ". Para aprovar assim mesmo, escreva a justificativa.", code="kit_below_store_value")
    plan = kit_plan(kit)
    cost = kit_cost_cents(kit)
    if plan.max_cost_cents and cost > plan.max_cost_cents:
        if not has_role(actor, Roles.GESTOR) or not note.strip():
            raise DomainError("Custo do kit acima do teto interno do box: só o Gestor aprova, com justificativa.",
                              code="kit_over_cost_cap")
    kit.status = CycleKit.Status.APPROVED
    kit.approved_by = actor
    kit.approved_at = timezone.now()
    kit.decision_note = note
    kit.save()
    Cycle.objects.filter(pk=kit.cycle_id).update(status=Cycle.Status.APPROVED)
    audit(actor, "kit_approved", kit, reason=note)
    return kit


@transaction.atomic
def reject_kit(kit: CycleKit, *, actor, note: str) -> CycleKit:
    require_role(actor, Roles.CURADOR, Roles.GESTOR)
    if not note.strip():
        raise DomainError("Rejeição exige justificativa.")
    if kit.status == CycleKit.Status.CLOSED:
        raise DomainError("Kit fechado não pode ser rejeitado; registre uma correção.")
    kit.status = CycleKit.Status.REJECTED
    kit.decision_note = note
    kit.save()
    audit(actor, "kit_rejected", kit, reason=note)
    return kit


@transaction.atomic
def substitute_line(line: KitLine, new_sku: SKU, *, actor, justification: str) -> KitLine:
    """CUR-04: troca com equivalência de categoria e unidade; troca incompatível é bloqueada."""
    require_role(actor, Roles.CURADOR, Roles.OPERACAO, Roles.GESTOR)
    if not justification.strip():
        raise DomainError("Substituição exige justificativa.")
    line = KitLine.objects.select_for_update().select_related("kit__cycle").get(pk=line.pk)
    kit = line.kit
    if line.status != KitLine.Status.ACTIVE:
        raise DomainError("Esta linha já foi substituída.")
    if kit.cycle.status in (Cycle.Status.SHIPPED, Cycle.Status.DELIVERED):
        raise DomainError("Kit já expedido. Registre uma ocorrência de reenvio em vez de alterar o conteúdo.")
    if new_sku.product.category_id not in _slot_categories(line):
        raise DomainError("O substituto precisa ser de uma categoria da mesma vaga do box.")
    if new_sku.pk == line.sku_id:
        raise DomainError("Escolha um SKU diferente.")
    compat = engine.check_compatibility(new_sku, kit.profile_version.data)
    if compat.status != "ok":
        raise DomainError(f"Substituição bloqueada: {new_sku.display_name} {compat.reason}.", code="incompatible")
    new_line = KitLine.objects.create(kit=kit, category_id=new_sku.product.category_id, slot=line.slot, sku=new_sku,
                                      quantity=line.quantity,
                                      unit_cost_cents=new_sku.cost_cents, replaces=line, justification=justification,
                                      decided_by=actor)
    line.status = KitLine.Status.SUBSTITUTED
    line.save(update_fields=["status"])
    if kit.status == CycleKit.Status.CLOSED:
        stock.reserve(new_sku, new_line.quantity, key=new_line.reserve_key, reference=kit, actor=actor,
                      reason=f"Substituição no kit {kit.cycle.code}")
        stock.release(line.reserve_key, actor=actor, reason="Substituído")
        from apps.logistics.services import sync_kit_shipment_lines

        sync_kit_shipment_lines(kit)
        freeze_store_prices(kit)  # o item que entrou agora também guarda os preços do dia
        kit.snapshot = build_snapshot(kit)
        kit.save(update_fields=["snapshot", "updated_at"])
    refresh_value_review(kit)
    audit(actor, "kit_line_substituted", kit, reason=justification,
          changes={"from": line.sku.code, "to": new_sku.code, "quantity": line.quantity})
    return new_line


def _editable_kit(kit_id: int) -> CycleKit:
    kit = CycleKit.objects.select_for_update().get(pk=kit_id)
    if kit.status not in (CycleKit.Status.SUGGESTED, CycleKit.Status.NEEDS_REVIEW):
        raise DomainError("Só dá para incluir ou tirar item antes da aprovação do kit. Depois, use a troca de item.")
    if not by_value(kit):
        raise DomainError("Este kit segue a quantidade fixa de cada vaga: use a troca de item ou gere nova sugestão.")
    return kit


@transaction.atomic
def add_kit_item(kit: CycleKit, slot_id: int, sku: SKU, *, actor) -> KitLine:
    """Inclui um item no kit montado pelo valor, em uma das vagas do box."""
    require_role(actor, Roles.CURADOR, Roles.OPERACAO, Roles.GESTOR)
    kit = _editable_kit(kit.pk)
    slot = next((line for line in kit.composition.ordered_lines() if line.pk == slot_id), None)
    if slot is None:
        raise DomainError("Vaga não encontrada neste box.")
    if sku.product.category_id not in slot.matching_category_ids() or sku.purpose not in BOX_PURPOSES:
        raise DomainError("O produto não pode entrar nesta vaga do box.")
    if kit.active_lines.filter(sku=sku).exists():
        raise DomainError("Este produto já está no kit.")
    compat = engine.check_compatibility(sku, kit.profile_version.data)
    if compat.status != "ok":
        raise DomainError(f"Inclusão bloqueada: {sku.display_name} {compat.reason}.", code="incompatible")
    if _stock_map().get(sku.pk, 0) < 1:
        raise DomainError(f"{sku.display_name} está sem estoque disponível.")
    line = KitLine.objects.create(kit=kit, category_id=sku.product.category_id, slot=slot, sku=sku, quantity=1,
                                  unit_cost_cents=sku.cost_cents, decided_by=actor)
    refresh_value_review(kit)
    audit(actor, "kit_item_added", kit, changes={"sku": sku.code})
    return line


@transaction.atomic
def remove_kit_item(line: KitLine, *, actor) -> None:
    """Tira um item do kit montado pelo valor. Cada vaga fica com pelo menos um."""
    require_role(actor, Roles.CURADOR, Roles.OPERACAO, Roles.GESTOR)
    kit = _editable_kit(line.kit_id)
    line = KitLine.objects.select_for_update().get(pk=line.pk)
    if line.status != KitLine.Status.ACTIVE:
        raise DomainError("Este item já não está no kit.")
    if not kit.active_lines.filter(slot_id=line.slot_id).exclude(pk=line.pk).exists():
        raise DomainError("É o único item desta vaga: troque por outro em vez de tirar.")
    line.status = KitLine.Status.REMOVED
    line.decided_by = actor
    line.save(update_fields=["status", "decided_by"])
    refresh_value_review(kit)
    audit(actor, "kit_item_removed", kit, changes={"sku": line.sku.code})


def build_snapshot(kit: CycleKit) -> dict:
    sub = kit.cycle.subscription
    return {
        "frozen_at": timezone.now().isoformat(),
        "cycle": kit.cycle.code,
        "plan": kit_plan(kit).code,
        "offer": kit.cycle.offer_snapshot,
        "composition": kit.composition.snapshot(),
        "kit_model": kit.kit_model.name if kit.kit_model else None,
        "box_template": kit.box_template.name if kit.box_template else None,
        "profile": {"version": kit.profile_version.version, **kit.profile_version.data},
        "engine_version": kit.engine_version,
        "lines": [
            {**line.sku.snapshot(), "kit_line_id": line.pk, "quantity": line.quantity, "unit_cost_cents": line.unit_cost_cents,
             "unit_public_cents": line.unit_public_cents, "unit_member_cents": line.unit_member_cents,
             "unit_fiscal_ref_cents": line.unit_fiscal_ref_cents,
             "replaces_sku": line.replaces.sku.code if line.replaces else None, "justification": line.justification}
            for line in kit.active_lines.select_related("sku__product__category", "replaces__sku")
        ],
        "price_cents": kit.cycle.price_cents,
        "shipping_cents": kit.cycle.shipping_cents,
    }


def freeze_store_prices(kit: CycleKit, *, at=None) -> None:
    """Guarda em cada linha vigente o preço público e o de membro do dia (sem promoção), como já acontece com o
    custo. É o valor na loja que a análise do box montado e o rateio da NF-e usam, mesmo que o produto mude de preço
    depois. Produto sem preço público guarda a referência fiscal aprovada, se houver. Linha já congelada não muda."""
    from apps.backoffice.box_advantage import product_prices
    from apps.core.services import get_setting
    from apps.fiscal.box_split import current_references

    member_on = bool(get_setting("subscriber_price_enabled"))
    lines = list(kit.active_lines.filter(prices_frozen_at__isnull=True).select_related("sku"))
    fiscal = current_references([line.sku_id for line in lines])
    at = at or timezone.now()
    for line in lines:
        sku = line.sku
        prices = product_prices({"purpose": sku.purpose, "price_cents": sku.price_cents,
                                 "member_price_cents": sku.member_price_cents}, promo_active=False, member_on=member_on)
        line.unit_public_cents, line.unit_member_cents, line.prices_frozen_at = prices["public"], prices["member"], at
        line.unit_fiscal_ref_cents = None if prices["public"] else fiscal.get(sku.pk)
        line.save(update_fields=["unit_public_cents", "unit_member_cents", "unit_fiscal_ref_cents", "prices_frozen_at"])


def close_kit(kit: CycleKit, *, actor) -> CycleKit:
    """Reserva o estoque e congela a composição. Ruptura bloqueia até decisão registrada."""
    require_role(actor, Roles.OPERACAO, Roles.CURADOR, Roles.GESTOR)
    with transaction.atomic():
        kit = CycleKit.objects.select_for_update().get(pk=kit.pk)
        if kit.status == CycleKit.Status.CLOSED:
            return kit
        if kit.status != CycleKit.Status.APPROVED:
            raise DomainError("Só kits aprovados pela curadoria podem ser fechados para separação.", code="kit_not_approved")
        from apps.logistics.services import box_payment

        if box_payment(kit.cycle)["full"]:
            raise DomainError("O pagamento deste box foi estornado por completo. Rejeite o kit em vez de fechar.",
                              code="box_refunded")
        try:
            for line in kit.active_lines.select_related("sku"):
                stock.reserve(line.sku, line.quantity, key=line.reserve_key, reference=kit, actor=actor,
                              reason=f"Kit {kit.cycle.code}")
        except stock.InsufficientStock as exc:
            transaction.set_rollback(True)
            failure = exc
        else:
            failure = None
            kit.status = CycleKit.Status.CLOSED
            kit.closed_at = timezone.now()
            freeze_store_prices(kit, at=kit.closed_at)
            kit.snapshot = build_snapshot(kit)
            kit.save()
            Cycle.objects.filter(pk=kit.cycle_id).update(status=Cycle.Status.RESERVED)
            from apps.logistics.services import create_shipment_for_kit

            create_shipment_for_kit(kit)
    if failure is not None:
        raise_alert(OperationalAlert.Kind.STOCKOUT, f"Ruptura no kit {kit.cycle.code}", detail=failure.message, obj=kit,
                    dedupe_key=f"stockout:{kit.pk}:{failure.data.get('sku')}")
        raise DomainError(f"Fechamento bloqueado por ruptura: {failure.message} Substitua o item ou aguarde reposição.",
                          code="stockout")
    audit(actor, "kit_closed", kit)
    return kit


def alert_profile_changed_after_close(dog, version) -> None:
    """PET-04: ciclo fechado conserva a versão anterior e gera alerta operacional."""
    affected = CycleKit.objects.filter(
        dog=dog, status__in=[CycleKit.Status.APPROVED, CycleKit.Status.CLOSED],
    ).exclude(cycle__status__in=[Cycle.Status.DELIVERED, Cycle.Status.CANCELED]).exclude(profile_version=version)
    for kit in affected:
        raise_alert(
            OperationalAlert.Kind.PROFILE_CHANGED,
            f"Perfil de {dog.name} mudou após o fechamento do kit {kit.cycle.code}",
            detail=f"Kit usa a versão {kit.profile_version.version}; nova versão {version.version}. Avalie se exige troca.",
            obj=kit, dedupe_key=f"profile-change:{kit.pk}:{version.version}",
        )
