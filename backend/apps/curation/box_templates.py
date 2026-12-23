"""Modelos de box: composições já validadas, prontas para reusar (Felipe, 23/12/2026).

Um modelo nasce de um kit da Curadoria ("Salvar como modelo") ou do zero, em Boxes e preços › Modelos de box. Guarda só
o nome e os produtos: custo, valor na loja, orçamento e estoque são sempre os de hoje.

Aplicar num kit é tudo ou nada: se algum produto não serve para o cão, acabou ou deixa uma vaga vazia, o kit não muda e
a mensagem diz o motivo de cada um. A aprovação e o fechamento continuam com as mesmas conferências.
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import Count

from apps.catalog.models import BOX_PURPOSES, SKU
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, require_role

from . import engine, services, value_fill
from .models import BoxTemplate, CycleKit, KitLine

MAX_ITEMS = 20


def assign_slots(skus, slots: list[tuple]) -> tuple[dict[int, int], list[str]]:
    """Distribui os produtos pelas vagas. `slots`: (id, nome, categorias aceitas). Devolve {sku: vaga} e as vagas que
    ficaram sem produto. Um produto que cabe em duas vagas cobre a que estiver faltando."""
    accepts = {slot_id: [s.pk for s in skus if s.product.category_id in cats] for slot_id, _, cats in slots}
    taken: dict[int, int] = {}

    def cover(slot_id, seen) -> bool:
        for sku_id in accepts[slot_id]:
            if sku_id in seen:
                continue
            seen.add(sku_id)
            if sku_id not in taken or cover(taken[sku_id], seen):
                taken[sku_id] = slot_id
                return True
        return False

    empty = [name for slot_id, name, _ in slots if not cover(slot_id, set())]
    for slot_id, _, _ in slots:
        for sku_id in accepts[slot_id]:
            taken.setdefault(sku_id, slot_id)
    return taken, empty


def slot_rules(composition) -> list[tuple]:
    if composition is None:
        return []
    return [(line.pk, line.display_name, line.matching_category_ids())
            for line in composition.ordered_lines() if line.quantity > 0]


def _skus(template: BoxTemplate) -> list[SKU]:
    return sorted(template.skus.all(), key=lambda s: s.display_name)


def templates(plan=None):
    qs = BoxTemplate.objects.select_related("plan", "created_by").prefetch_related("skus__product__category")
    if plan is not None:
        qs = qs.filter(plan=plan)
    return qs.annotate(times_used=Count("kits"))


def sku_problem(sku: SKU, available: int) -> str | None:
    """Por que o produto não pode ir num box hoje, sem olhar um cão em particular."""
    if not sku.is_active or not sku.product.is_active:
        return "produto inativo"
    if sku.purpose not in BOX_PURPOSES:
        return "não está liberado para box"
    missing = sku.missing_box_data()
    if missing:
        return "falta “Indicação para o box” (" + " e ".join(missing) + ")"
    if available < 1:
        return "sem estoque"
    return None


def overview(template: BoxTemplate, *, stock: dict[int, int], slots: list[tuple], limits) -> dict:
    """O modelo com os números de hoje. `limits` None = regra do valor desligada ou box sem preço publicado."""
    skus = _skus(template)
    taken, empty = assign_slots(skus, slots)
    names = {slot_id: name for slot_id, name, _ in slots}
    items = []
    for sku in skus:
        available = stock.get(sku.pk, 0)
        problem = sku_problem(sku, available)
        if problem is None and sku.pk not in taken:
            problem = "não pertence a nenhuma vaga deste box"
        items.append({"sku_id": sku.pk, "code": sku.code, "name": sku.display_name, "slot": names.get(taken.get(sku.pk)),
                      "price_cents": value_fill.sku_price(sku), "cost_cents": sku.cost_cents, "available": available,
                      "problem": problem})
    value, cost = sum(i["price_cents"] for i in items), sum(i["cost_cents"] for i in items)
    target = limits.target_cents if limits else None
    cap = limits.max_cost_cents if limits else template.plan.max_cost_cents
    problems = [f"{i['name']}: {i['problem']}" for i in items if i["problem"]]
    problems += [f"Falta um produto da vaga {name}" for name in empty]
    if target is not None and value < target:
        problems.append(f"Faltam {value_fill.money(target - value)} para os itens valerem o preço do box")
    if cap is not None and cost > cap:
        problems.append(f"Custo {value_fill.money(cost - cap)} acima do limite")
    blocked = bool(empty) or any(i["problem"] for i in items)
    return {
        "id": template.pk, "plan_id": template.plan_id, "name": template.name, "notes": template.notes,
        "is_active": template.is_active, "items": items, "value_cents": value, "target_cents": target,
        "cost_cents": cost, "max_cost_cents": cap, "within_budget": cap is None or cost <= cap,
        "reaches_value": target is None or value >= target, "problems": problems,
        "boxes_possible": 0 if blocked or not items else min(i["available"] for i in items),
        "times_used": getattr(template, "times_used", None), "created_at": template.created_at,
        "created_by": (template.created_by.full_name or template.created_by.email) if template.created_by else None,
    }


# ---------------------------------------------------------------- cadastro


def _clean_name(plan, name: str, exclude_pk=None) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise DomainError("Dê um nome ao modelo.")
    if len(name) > 80:
        raise DomainError("O nome do modelo vai até 80 letras.")
    if BoxTemplate.objects.filter(plan=plan, name__iexact=name).exclude(pk=exclude_pk).exists():
        raise DomainError(f"Já existe um modelo “{name}” no {plan.name}.")
    return name


def _check_new_skus(plan, sku_ids: set[int]) -> None:
    allowed = set().union(*(cats for _, _, cats in slot_rules(plan.current_composition())), set())
    found = {s.pk: s for s in SKU.objects.filter(pk__in=sku_ids).select_related("product")}
    if set(sku_ids) - set(found):
        raise DomainError("Produto não encontrado. Atualize a tela e escolha de novo.")
    wrong = [s.display_name for s in found.values()
             if s.product.category_id not in allowed or s.purpose not in BOX_PURPOSES]
    if wrong:
        raise DomainError(f"Não pode entrar no {plan.name}: {', '.join(sorted(wrong))}.")


def _check_content(plan, sku_ids: set[int], exclude_pk=None) -> None:
    if not sku_ids:
        raise DomainError("Escolha pelo menos um produto.")
    if len(sku_ids) > MAX_ITEMS:
        raise DomainError(f"Um modelo vai até {MAX_ITEMS} produtos.")
    for other in BoxTemplate.objects.filter(plan=plan).exclude(pk=exclude_pk).prefetch_related("skus"):
        if {s.pk for s in other.skus.all()} == sku_ids:
            where = "" if other.is_active else " (arquivado)"
            raise DomainError(f"Estes mesmos produtos já estão no modelo “{other.name}”{where}.")


@transaction.atomic
def create(plan, *, name: str, sku_ids, notes: str = "", actor) -> BoxTemplate:
    require_role(actor, Roles.GESTOR, Roles.CURADOR)
    ids = set(sku_ids)
    name = _clean_name(plan, name)
    _check_content(plan, ids)
    _check_new_skus(plan, ids)
    template = BoxTemplate.objects.create(plan=plan, name=name, notes=notes.strip(), created_by=actor)
    template.skus.set(ids)
    audit(actor, "box_template_created", template, changes={"produtos": sorted(ids)})
    return template


def create_from_kit(kit: CycleKit, *, name: str, notes: str = "", actor) -> BoxTemplate:
    """O conteúdo vigente do kit vira modelo, em qualquer etapa (inclusive já enviado)."""
    if kit.active_lines.filter(quantity__gt=1).exists():
        raise DomainError("Este kit repete um produto, e o modelo guarda cada produto uma vez. Monte o modelo do zero.")
    return create(services.kit_plan(kit), name=name, notes=notes, actor=actor,
                  sku_ids=kit.active_lines.values_list("sku_id", flat=True))


@transaction.atomic
def update(template: BoxTemplate, *, actor, name=None, notes=None, sku_ids=None, is_active=None) -> BoxTemplate:
    require_role(actor, Roles.GESTOR, Roles.CURADOR)
    template = BoxTemplate.objects.select_for_update(of=("self",)).select_related("plan").get(pk=template.pk)
    changes: dict = {}

    def change(field, value):
        if getattr(template, field) != value:
            changes[field] = {"antes": getattr(template, field), "depois": value}
            setattr(template, field, value)

    if name is not None:
        change("name", _clean_name(template.plan, name, template.pk))
    if notes is not None:
        change("notes", notes.strip())
    if is_active is not None:
        change("is_active", is_active)
    if sku_ids is not None:
        before, ids = set(template.skus.values_list("pk", flat=True)), set(sku_ids)
        if before != ids:
            _check_content(template.plan, ids, template.pk)
            # Só confere o que entrou agora: um produto antigo que saiu do box aparece como aviso, sem travar a edição.
            _check_new_skus(template.plan, ids - before)
            template.skus.set(ids)
            changes["produtos"] = {"antes": sorted(before), "depois": sorted(ids)}
    if changes:
        template.save()
        audit(actor, "box_template_updated", template, changes=changes)
    return template


@transaction.atomic
def delete(template: BoxTemplate, *, actor) -> None:
    """Apaga só o modelo. Kits que saíram dele ficam como estão."""
    require_role(actor, Roles.GESTOR, Roles.CURADOR)
    audit(actor, "box_template_deleted", template,
          changes={"produtos": sorted(template.skus.values_list("pk", flat=True))})
    template.delete()


# ---------------------------------------------------------------- uso no kit


def _kit_problems(skus: list[SKU], profile: dict, stock: dict[int, int], slots: list[tuple]) -> tuple[dict[int, int], list[str]]:
    taken, empty = assign_slots(skus, slots)
    out = []
    for sku in skus:
        why = sku_problem(sku, stock.get(sku.pk, 0))
        if why is None and sku.pk not in taken:
            why = "não pertence a nenhuma vaga deste box"
        if why is None:
            compat = engine.check_compatibility(sku, profile)
            why = None if compat.status == "ok" else compat.reason
        if why:
            out.append(f"{sku.display_name}: {why}")
    return taken, out + [f"falta um produto da vaga {name}" for name in empty]


def options_for_kit(kit: CycleKit) -> list[dict]:
    """Modelos ativos do box deste kit, com o que impede cada um para este cão. Os que servem vêm primeiro."""
    from apps.backoffice.box_price_rule import fill_limits

    plan = services.kit_plan(kit)
    rows = list(templates(plan).filter(is_active=True))
    if not rows:
        return []
    stock, slots, limits = services._stock_map(), slot_rules(kit.composition), fill_limits(plan)
    out = []
    for template in rows:
        view = overview(template, stock=stock, slots=slots, limits=limits)
        _, blocks = _kit_problems(_skus(template), kit.profile_version.data, stock, slots)
        out.append({k: view[k] for k in ("id", "name", "notes", "items", "value_cents", "target_cents", "cost_cents",
                                         "max_cost_cents", "within_budget", "reaches_value")} | {"blocks": blocks})
    return sorted(out, key=lambda r: (bool(r["blocks"]), r["name"]))


def _review_reasons(kit: CycleKit, limits) -> list[str]:
    """Avisos do kit com o conteúdo novo. O de valor na loja entra depois, em refresh_value_review."""
    profile = kit.profile_version.data
    missing = kit.dog.missing_required_fields()
    out = [engine.incomplete_dog_reason(missing)] if missing else []
    if profile.get("health_conditions"):
        out.append(engine.health_reason(profile))
    history, _ = services._history(kit.cycle)
    repeated = [line.sku.display_name for line in kit.active_lines.select_related("sku__product") if line.sku_id in history]
    if repeated:
        out.append("Já foi para este cão há pouco tempo: " + ", ".join(repeated))
    cost = services.kit_cost_cents(kit)
    if limits and limits.max_cost_cents is not None and cost > limits.max_cost_cents:
        out.append(f"Custo dos itens {value_fill.money(cost)} acima do limite de {value_fill.money(limits.max_cost_cents)} "
                   "que ainda deixa a trava por caixa: confira antes de aprovar")
    return out


@transaction.atomic
def apply(kit: CycleKit, template: BoxTemplate, *, actor) -> CycleKit:
    """Troca o conteúdo do kit pelo do modelo. O que sai fica no histórico do kit."""
    from apps.backoffice.box_price_rule import fill_limits

    require_role(actor, Roles.CURADOR, Roles.OPERACAO, Roles.GESTOR)
    kit = services._editable_kit(kit.pk)
    plan = services.kit_plan(kit)
    if template.plan_id != plan.pk:
        raise DomainError(f"Este modelo é do {template.plan.name} e o kit é do {plan.name}.")
    if not template.is_active:
        raise DomainError("Este modelo está arquivado.")
    skus = list(template.skus.select_related("product").prefetch_related("contains"))
    if not skus:
        raise DomainError("Este modelo está sem produtos.")
    slot_by_sku, problems = _kit_problems(skus, kit.profile_version.data, services._stock_map(), slot_rules(kit.composition))
    if problems:
        raise DomainError("O modelo não serve para este kit. " + "; ".join(problems) + ".", code="box_template_unfit")

    current = {line.sku_id: line for line in kit.active_lines}
    before = sorted(kit.active_lines.values_list("sku__code", flat=True))
    wanted = {s.pk for s in skus}
    for sku_id, line in current.items():
        if sku_id not in wanted:
            line.status, line.decided_by = KitLine.Status.REMOVED, actor
            line.save(update_fields=["status", "decided_by"])
    for sku in skus:
        slot_id = slot_by_sku[sku.pk]
        line = current.get(sku.pk)
        if line is None:
            KitLine.objects.create(kit=kit, category_id=sku.product.category_id, slot_id=slot_id, sku=sku, quantity=1,
                                   unit_cost_cents=sku.cost_cents, decided_by=actor)
        elif line.slot_id != slot_id:
            line.slot_id = slot_id
            line.save(update_fields=["slot"])
    kit.box_template = template
    kit.review_reasons = _review_reasons(kit, fill_limits(plan))
    kit.save(update_fields=["box_template", "review_reasons", "updated_at"])
    services.refresh_value_review(kit)
    audit(actor, "box_template_applied", kit, changes={"modelo": template.name, "antes": before,
                                                       "depois": sorted(s.code for s in skus)})
    return kit
