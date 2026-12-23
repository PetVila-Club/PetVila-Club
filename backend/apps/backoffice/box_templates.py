"""Modelos de box no /admin: aba em Boxes e preços e uso no kit da Curadoria. Regras em apps.curation.box_templates."""

from __future__ import annotations

from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import Roles, has_role, require_role

READ = (Roles.GESTOR, Roles.CURADOR, Roles.OPERACAO, Roles.FINANCEIRO)
EDIT = (Roles.GESTOR, Roles.CURADOR)
APPLY = (Roles.GESTOR, Roles.CURADOR, Roles.OPERACAO)


class TemplateInput(serializers.Serializer):
    plan_id = serializers.IntegerField(required=False)
    kit_id = serializers.IntegerField(required=False)
    name = serializers.CharField(max_length=80)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    sku_ids = serializers.ListField(child=serializers.IntegerField(), required=False, max_length=100)


class TemplatePatch(serializers.Serializer):
    name = serializers.CharField(max_length=80, required=False)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    sku_ids = serializers.ListField(child=serializers.IntegerField(), required=False, max_length=100)
    is_active = serializers.BooleanField(required=False)


def _slot_options(line, stock: dict[int, int]) -> dict:
    """Produtos que podem entrar na vaga, com o preço, o custo e o saldo de hoje."""
    from apps.curation import value_fill
    from apps.curation.box_templates import sku_problem
    from apps.plans.box_stock import _candidates

    rows = [{"sku_id": s.pk, "code": s.code, "name": s.display_name, "category": s.product.category.name,
             "price_cents": value_fill.sku_price(s), "cost_cents": s.cost_cents, "available": stock.get(s.pk, 0),
             "problem": sku_problem(s, stock.get(s.pk, 0))} for s in _candidates(line)]
    return {"id": line.pk, "label": line.display_name, "products": sorted(rows, key=lambda r: (bool(r["problem"]), r["name"]))}


@api_view(["GET", "POST"])
def box_templates(request):
    from apps.backoffice.box_price_rule import fill_limits
    from apps.curation import box_templates as service
    from apps.curation.models import CycleKit
    from apps.curation.services import _stock_map
    from apps.plans.models import Plan

    if request.method == "POST":
        require_role(request.user, *EDIT)
        data = TemplateInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        common = {"name": v["name"], "notes": v.get("notes", ""), "actor": request.user}
        if v.get("kit_id"):
            template = service.create_from_kit(get_object_or_404(CycleKit, pk=v["kit_id"]), **common)
        elif v.get("plan_id"):
            template = service.create(get_object_or_404(Plan, pk=v["plan_id"]), sku_ids=v.get("sku_ids") or [], **common)
        else:
            raise DomainError("Escolha o box do modelo.")
        return Response({"id": template.pk, "name": template.name}, status=201)

    require_role(request.user, *READ)
    stock = _stock_map()
    rows = list(service.templates())
    plans = []
    for plan in Plan.objects.order_by("sort"):
        mine = [t for t in rows if t.plan_id == plan.pk]
        composition = plan.current_composition()
        if not mine and (composition is None or not plan.is_active):
            continue
        limits, slots = fill_limits(plan), service.slot_rules(composition)
        plans.append({
            "id": plan.pk, "code": plan.code, "name": plan.name,
            "target_cents": limits.target_cents if limits else None,
            "max_cost_cents": limits.max_cost_cents if limits else plan.max_cost_cents,
            "slots": [_slot_options(line, stock) for line in composition.ordered_lines() if line.quantity > 0]
            if composition else [],
            "templates": [service.overview(t, stock=stock, slots=slots, limits=limits) for t in mine],
        })
    return Response({"plans": plans, "can_edit": has_role(request.user, *EDIT)})


@api_view(["PATCH", "DELETE"])
def box_template_detail(request, pk: int):
    from apps.curation import box_templates as service
    from apps.curation.models import BoxTemplate

    require_role(request.user, *EDIT)
    template = get_object_or_404(BoxTemplate.objects.select_related("plan"), pk=pk)
    if request.method == "DELETE":
        service.delete(template, actor=request.user)
        return Response(status=204)
    data = TemplatePatch(data=request.data)
    data.is_valid(raise_exception=True)
    template = service.update(template, actor=request.user, **data.validated_data)
    return Response({"id": template.pk, "name": template.name})


@api_view(["POST"])
def kit_apply_template(request, pk: int):
    from apps.curation import box_templates as service
    from apps.curation.models import BoxTemplate, CycleKit

    require_role(request.user, *APPLY)
    kit = get_object_or_404(CycleKit, pk=pk)
    try:
        template_id = int(request.data.get("template_id"))
    except (TypeError, ValueError) as exc:
        raise DomainError("Escolha um modelo.") from exc
    service.apply(kit, get_object_or_404(BoxTemplate.objects.select_related("plan"), pk=template_id), actor=request.user)
    return Response({"ok": True})
