"""Estoque fino (lotes, inspeção, movimentos), ocorrências de entrega, troca de item do kit e documento fiscal.

Fase 3 da migração do /painel/ para o /admin. As regras continuam nos serviços de cada app.
"""
from __future__ import annotations

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, has_role, require_role
from . import board_cleanup
from apps.inventory.models import Lot, StockLevel, StockMovement

STOCK_READ = (Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR, Roles.FINANCEIRO)
STOCK_EDIT = (Roles.GESTOR, Roles.OPERACAO)
FISCAL_EDIT = (Roles.GESTOR, Roles.FINANCEIRO)
CURATION = (Roles.GESTOR, Roles.CURADOR, Roles.OPERACAO)


def _name(user) -> str:
    return (user.full_name or user.email) if user else "Sistema"


# ---------------------------------------------------------------- estoque


@api_view(["GET"])
def stock_levels(request):
    require_role(request.user, *STOCK_READ)
    qs = StockLevel.objects.select_related("sku__product").order_by("sku__product__name", "sku__code")
    f = request.query_params.get("filter")
    if f == "quarantine":
        qs = qs.filter(quarantine__gt=0)
    elif f == "damaged":
        qs = qs.filter(damaged__gt=0)
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(sku__code__icontains=q) | Q(sku__product__name__icontains=q))
    rows = [{"sku_id": s.sku_id, "sku_code": s.sku.code, "name": s.sku.display_name, "physical": s.physical,
             "reserved": s.reserved, "available": s.available, "damaged": s.damaged, "quarantine": s.quarantine,
             "in_transit": s.in_transit, "updated_at": s.updated_at} for s in qs[:500]]
    return Response({"levels": rows, "can_edit": has_role(request.user, *STOCK_EDIT),
                     "totals": {"quarantine": sum(r["quarantine"] for r in rows), "damaged": sum(r["damaged"] for r in rows)}})


class ReceiveInput(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=1)
    lot_code = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    expires_on = serializers.DateField(required=False, allow_null=True, default=None)
    storage = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class QuarantineInput(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=1)
    approved = serializers.BooleanField()
    reason = serializers.CharField(max_length=255)


@api_view(["POST"])
def stock_action(request, sku_id: int, verb: str):
    from apps.inventory import services as stock

    require_role(request.user, *STOCK_EDIT)
    sku = get_object_or_404(SKU, pk=sku_id)
    StockLevel.objects.get_or_create(sku=sku)
    if verb == "receive":
        data = ReceiveInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        stock.receive(sku, v["quantity"], actor=request.user, lot_code=v["lot_code"].strip(), expires_on=v["expires_on"],
                      storage=v["storage"].strip())
    elif verb == "inspect":
        data = QuarantineInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        stock.resolve_quarantine(sku, v["quantity"], approved=v["approved"], actor=request.user, reason=v["reason"])
    else:
        raise DomainError("Ação desconhecida.")
    return Response({"ok": True})


@api_view(["GET"])
def lots_list(request):
    require_role(request.user, *STOCK_READ)
    qs = Lot.objects.select_related("sku__product").order_by("expires_on", "-received_on")
    f = request.query_params.get("filter") or "open"
    if f == "open":
        qs = qs.filter(quantity_remaining__gt=0)
    elif f == "blocked":
        qs = qs.filter(is_blocked=True)
    elif f == "expiring":
        qs = qs.filter(quantity_remaining__gt=0, expires_on__lte=timezone.localdate() + timezone.timedelta(days=60))
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(sku__code__icontains=q) | Q(sku__product__name__icontains=q))
    today = timezone.localdate()
    return Response({"can_edit": has_role(request.user, *STOCK_EDIT), "lots": [
        {"id": lot.pk, "code": lot.code, "sku_code": lot.sku.code, "name": lot.sku.display_name,
         "expires_on": lot.expires_on, "days_to_expire": (lot.expires_on - today).days if lot.expires_on else None,
         "received_on": lot.received_on, "quantity_received": lot.quantity_received,
         "quantity_remaining": lot.quantity_remaining, "storage_conditions": lot.storage_conditions,
         "is_blocked": lot.is_blocked} for lot in qs[:500]]})


@api_view(["PATCH"])
def lot_detail(request, pk: int):
    require_role(request.user, *STOCK_EDIT)
    lot = get_object_or_404(Lot, pk=pk)
    blocked = request.data.get("is_blocked")
    reason = (request.data.get("reason") or "").strip()
    if not isinstance(blocked, bool):
        raise DomainError("Informe se o lote fica bloqueado.")
    if not reason:
        raise DomainError("Informe o motivo do bloqueio ou da liberação.")
    lot.is_blocked = blocked
    lot.save(update_fields=["is_blocked"])
    audit(request.user, "lot_blocked" if blocked else "lot_released", lot, reason=reason)
    return Response({"ok": True})


@api_view(["GET"])
def stock_movements(request):
    require_role(request.user, *STOCK_READ)
    qs = StockMovement.objects.select_related("sku__product", "lot", "actor").order_by("-created_at")
    if request.query_params.get("kind"):
        qs = qs.filter(kind=request.query_params["kind"])
    if request.query_params.get("sku"):
        qs = qs.filter(sku_id=request.query_params["sku"])
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(sku__code__icontains=q) | Q(sku__product__name__icontains=q) | Q(reason__icontains=q)
                       | Q(reference_id__icontains=q))
    return Response({"kinds": [{"value": v, "label": label} for v, label in StockMovement.Kind.choices], "movements": [
        {"id": m.pk, "created_at": m.created_at, "kind": m.kind, "kind_label": m.get_kind_display(),
         "sku_code": m.sku.code, "name": m.sku.display_name, "quantity": m.quantity, "lot": m.lot.code if m.lot_id else "",
         "reason": m.reason, "actor": _name(m.actor), "reference": f"{m.reference_type} {m.reference_id}".strip()}
        for m in qs[:400]]})


# ---------------------------------------------------------------- ocorrências de entrega


def incident_row(i) -> dict:
    return {"id": i.pk, "kind": i.kind, "kind_label": i.get_kind_display(), "source_label": i.get_source_display(),
            "status": i.status, "status_label": i.get_status_display(), "description": i.description,
            "resolution": i.resolution, "resend": {"id": i.resend_id, "number": i.resend.number} if i.resend_id else None,
            "created_by": _name(i.created_by), "created_at": i.created_at,
            "shipment": {"id": i.shipment_id, "number": i.shipment.number}}


class IncidentInput(serializers.Serializer):
    kind = serializers.CharField()
    source = serializers.CharField()
    description = serializers.CharField(max_length=2000)


class ReturnInput(serializers.Serializer):
    sku_code = serializers.CharField()
    quantity = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=255)


def shipment_extra(request, shipment, verb: str) -> None:
    """Ocorrência e devolução de um envio (chamado por views.shipment_action)."""
    from apps.logistics import services
    from apps.logistics.models import Incident

    if verb == "incident":
        data = IncidentInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        if v["kind"] not in Incident.Kind.values or v["source"] not in Incident.Source.values:
            raise DomainError("Tipo ou origem inválidos.")
        services.open_incident(shipment, kind=v["kind"], source=v["source"], description=v["description"], actor=request.user)
    elif verb == "return":
        data = ReturnInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        sku = SKU.objects.filter(code=v["sku_code"]).first()
        if sku is None:
            raise DomainError("SKU não encontrado neste envio.")
        services.register_return(shipment, sku, v["quantity"], actor=request.user, reason=v["reason"])
    else:
        raise DomainError("Ação desconhecida.")


@api_view(["GET"])
def incidents_list(request):
    require_role(request.user, Roles.GESTOR, Roles.OPERACAO, Roles.ATENDIMENTO)
    from apps.logistics.models import Incident

    qs = Incident.objects.select_related("shipment", "resend", "created_by").order_by("-created_at")
    status = request.query_params.get("status") or "open"
    if status != "all":
        qs = qs.filter(status=status)
    return Response({"incidents": [incident_row(i) for i in qs[:300]],
                     "kinds": [{"value": v, "label": label} for v, label in Incident.Kind.choices],
                     "sources": [{"value": v, "label": label} for v, label in Incident.Source.choices]})


class ResendInput(serializers.Serializer):
    items = serializers.DictField(child=serializers.IntegerField(min_value=1), allow_empty=False)
    reason = serializers.CharField(max_length=500)


@api_view(["POST"])
def incident_action(request, pk: int, verb: str):
    from apps.logistics import services
    from apps.logistics.models import Incident

    incident = get_object_or_404(Incident.objects.select_related("shipment"), pk=pk)
    if verb == "resend":
        data = ResendInput(data=request.data)
        data.is_valid(raise_exception=True)
        items = []
        for code, qty in data.validated_data["items"].items():
            sku = SKU.objects.filter(code=code).first()
            if sku is None:
                raise DomainError(f"SKU {code} não encontrado.")
            items.append((sku, qty))
        services.create_resend(incident, items, actor=request.user, reason=data.validated_data["reason"])
    elif verb == "resolve":
        require_role(request.user, Roles.GESTOR, Roles.OPERACAO, Roles.ATENDIMENTO)
        note = (request.data.get("note") or "").strip()
        if not note:
            raise DomainError("Descreva a solução.")
        incident.status = Incident.Status.RESOLVED
        incident.resolution = note
        incident.save(update_fields=["status", "resolution", "updated_at"])
        audit(request.user, "incident_resolved", incident, reason=note)
    else:
        raise DomainError("Ação desconhecida.")
    incident.refresh_from_db()
    return Response(incident_row(incident))


# ---------------------------------------------------------------- documento fiscal


class FiscalInput(serializers.Serializer):
    status = serializers.CharField(required=False)
    document_type = serializers.CharField(max_length=20, required=False)
    number = serializers.CharField(max_length=20, required=False, allow_blank=True)
    series = serializers.CharField(max_length=5, required=False, allow_blank=True)
    access_key = serializers.CharField(max_length=60, required=False, allow_blank=True)
    file_url = serializers.URLField(required=False, allow_blank=True)
    amount_cents = serializers.IntegerField(min_value=0, required=False)
    rejection_reason = serializers.CharField(required=False, allow_blank=True)
    decision_note = serializers.CharField(required=False, allow_blank=True)


def fiscal_row(d) -> dict:
    from apps.fiscal import cycle_payment, focusnfe
    from apps.fiscal.services import has_danfe_label, is_cycle, notices, problems

    from .label_printing import last_job

    payment = None
    if is_cycle(d.shipment) and d.status in ("pending", "rejected"):
        found = cycle_payment.resolve(d.shipment.cycle, d.payment_form_override)
        payment = {"form": found.form, "label": found.label, "source": found.source, "problem": found.problem,
                   "can_override": found.can_override, "note": d.payment_form_note,
                   "options": [{"value": f, "label": cycle_payment.FORM_LABELS[f]} for f in cycle_payment.MANUAL_FORMS]}
    issuable = d.status in ("pending", "rejected") or (d.status == "authorized" and d.is_test
                                                      and focusnfe.environment() == "producao")
    return {"id": d.pk, "status": d.status, "status_label": d.get_status_display(), "procedure": d.procedure,
            "procedure_label": d.get_procedure_display(),
            "document_type": d.document_type, "number": d.number, "series": d.series, "access_key": d.access_key,
            "file_url": d.file_url, "xml_url": d.xml_url, "has_danfe_label": has_danfe_label(d),
            "danfe_print": last_job(d.shipment, "danfe") if has_danfe_label(d) else None, "amount_cents": d.amount_cents,
            "rejection_reason": d.rejection_reason, "decision_note": d.decision_note,
            "provider_ref": d.provider_ref, "provider_environment": d.provider_environment, "is_test": d.is_test,
            "payment": payment, "provider_message": d.provider_message, "issued_at": d.issued_at,
            "emitter": {"configured": focusnfe.configured(), "environment": focusnfe.environment()},
            "can_issue": focusnfe.configured() and issuable and d.shipment.status not in ("shipped", "delivered", "canceled"),
            "problems": problems(d) if focusnfe.configured() and issuable else [],
            "notices": notices(d) if issuable and d.shipment.kind != "resend" else [],
            "updated_by": _name(d.updated_by) if d.updated_by_id else None, "updated_at": d.updated_at}


@api_view(["GET", "PATCH"])
def fiscal_detail(request, pk: int):
    from apps.fiscal.models import FiscalDocument

    require_role(request.user, Roles.GESTOR, Roles.FINANCEIRO, Roles.OPERACAO)
    doc = get_object_or_404(FiscalDocument, pk=pk)
    if request.method == "PATCH":
        require_role(request.user, *FISCAL_EDIT)
        data = FiscalInput(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        v = {k: (val.strip() if isinstance(val, str) else val) for k, val in data.validated_data.items()}
        status = v.get("status", doc.status)
        if status not in FiscalDocument.Status.values:
            raise DomainError("Situação inválida.")
        merged = {**{k: getattr(doc, k) for k in v}, **v}
        if status == FiscalDocument.Status.AUTHORIZED and not (merged.get("number") or doc.number):
            raise DomainError("Documento autorizado precisa do número.")
        if status == FiscalDocument.Status.REJECTED and not (merged.get("rejection_reason") or doc.rejection_reason):
            raise DomainError("Informe o motivo da rejeição.")
        if status == FiscalDocument.Status.NOT_REQUIRED and not (merged.get("decision_note") or doc.decision_note):
            raise DomainError("Registre a decisão fiscal que dispensa o documento.")
        for k, val in v.items():
            setattr(doc, k, val)
        doc.updated_by = request.user
        doc.save()
        audit(request.user, "fiscal_document_updated", doc, reason=doc.rejection_reason or doc.decision_note,
              changes={"status": doc.status, "number": doc.number})
    return Response({**fiscal_row(doc), "can_edit": has_role(request.user, *FISCAL_EDIT),
                     "statuses": [{"value": s, "label": label} for s, label in FiscalDocument.Status.choices]})


# ---------------------------------------------------------------- troca de item do kit


@api_view(["GET"])
def kit_detail(request, pk: int):
    from apps.curation.engine import check_compatibility
    from apps.curation.models import CycleKit, KitLine
    from apps.catalog.models import BOX_PURPOSES
    from apps.curation import value_fill
    from apps.curation.services import _slot_categories, by_value, kit_cost_cents, kit_plan, kit_value

    require_role(request.user, *CURATION, Roles.ATENDIMENTO)
    kit = get_object_or_404(CycleKit.objects.select_related("dog", "cycle__subscription__user", "profile_version",
                                                               "box_template"), pk=pk)
    profile = kit.profile_version.data if kit.profile_version_id else {}
    can_swap = has_role(request.user, *CURATION) and kit.cycle.status not in ("shipped", "delivered")
    stock = {s.sku_id: s.available for s in StockLevel.objects.all()}
    lines = []
    for line in kit.lines.select_related("sku__product", "category", "replaces__sku", "decided_by", "slot").order_by("pk"):
        row = {"id": line.pk, "status": line.status, "status_label": line.get_status_display(),
               "category": line.category.name, "sku_code": line.sku.code, "name": line.sku.display_name,
               "quantity": line.quantity, "unit_cost_cents": line.unit_cost_cents or line.sku.cost_cents,
               "replaces": line.replaces.sku.code if line.replaces_id else None, "justification": line.justification,
               "decided_by": _name(line.decided_by) if line.decided_by_id else None, "candidates": [],
               "slot_id": line.slot_id, "price_cents": (line.unit_public_cents if line.prices_frozen_at
                                                        else value_fill.sku_price(line.sku)) or 0}
        compat = check_compatibility(line.sku, profile)
        row["compat"] = "ok" if compat.status == "ok" else compat.reason
        if can_swap and line.status == KitLine.Status.ACTIVE:
            cats = _slot_categories(line)
            for sku in SKU.objects.filter(is_active=True, product__is_active=True, product__category_id__in=cats) \
                    .exclude(pk=line.sku_id).select_related("product").order_by("product__name")[:60]:
                c = check_compatibility(sku, profile)
                if c.status == "ok":
                    row["candidates"].append({"id": sku.pk, "code": sku.code, "name": sku.display_name,
                                              "cost_cents": sku.cost_cents, "available": stock.get(sku.pk, 0),
                                              "price_cents": value_fill.sku_price(sku)})
        lines.append(row)
    # Kit montado pelo valor, ainda em sugestão: dá para incluir ou tirar itens até chegar ao valor do box.
    can_edit_items = can_swap and by_value(kit) and kit.status in ("suggested", "needs_review")
    slots = []
    if can_edit_items:
        in_kit = {line.sku_id for line in kit.active_lines}
        for slot in kit.composition.ordered_lines():
            options = [sku for sku in SKU.objects.filter(is_active=True, product__is_active=True, purpose__in=BOX_PURPOSES,
                                                         product__category_id__in=slot.matching_category_ids())
                       .exclude(pk__in=in_kit).select_related("product").order_by("product__name")[:80]
                       if stock.get(sku.pk, 0) > 0 and check_compatibility(sku, profile).status == "ok"]
            slots.append({"id": slot.pk, "label": slot.display_name, "items": sum(1 for r in lines if r["slot_id"] == slot.pk
                                                                                  and r["status"] == "active"),
                          "options": [{"id": s.pk, "code": s.code, "name": s.display_name, "cost_cents": s.cost_cents,
                                       "available": stock.get(s.pk, 0), "price_cents": value_fill.sku_price(s)}
                                      for s in options]})
    plan = kit_plan(kit)
    from apps.curation import box_templates
    from .box_templates import EDIT as TEMPLATE_EDIT

    return Response({"id": kit.pk, "code": kit.cycle.code, "status": kit.status, "status_label": kit.get_status_display(),
                     "dog": kit.dog.name, "customer": _name(kit.cycle.subscription.user), "plan": plan.name if plan else "",
                     "cost_cents": kit_cost_cents(kit), "max_cost_cents": plan.max_cost_cents if plan else None,
                     "review_reasons": kit.review_reasons, "profile": profile, "lines": lines, "can_swap": can_swap,
                     "value": kit_value(kit), "can_edit_items": can_edit_items, "slots": slots,
                     "template": kit.box_template.name if kit.box_template_id else None,
                     "templates": box_templates.options_for_kit(kit) if can_edit_items else [],
                     "can_save_template": has_role(request.user, *TEMPLATE_EDIT) and kit.active_lines.exists(),
                     "archived": kit.archived_at is not None, "can_archive": board_cleanup.can_archive(kit),
                     "can_delete": has_role(request.user, Roles.GESTOR)})


@api_view(["POST"])
def kit_item_add(request, pk: int):
    from apps.curation.models import CycleKit
    from apps.curation.services import add_kit_item

    require_role(request.user, *CURATION)
    kit = get_object_or_404(CycleKit, pk=pk)
    try:
        slot_id, sku_id = int(request.data.get("slot_id")), int(request.data.get("sku_id"))
    except (TypeError, ValueError) as exc:
        raise DomainError("Escolha a vaga e o produto.") from exc
    add_kit_item(kit, slot_id, get_object_or_404(SKU.objects.select_related("product"), pk=sku_id), actor=request.user)
    return Response({"ok": True})


@api_view(["POST"])
def kit_line_remove(request, pk: int):
    from apps.curation.models import KitLine
    from apps.curation.services import remove_kit_item

    require_role(request.user, *CURATION)
    remove_kit_item(get_object_or_404(KitLine, pk=pk), actor=request.user)
    return Response({"ok": True})


class SwapInput(serializers.Serializer):
    sku_id = serializers.IntegerField()
    justification = serializers.CharField(max_length=1000)


@api_view(["POST"])
def kit_line_swap(request, pk: int):
    from django.db import transaction

    from apps.curation.models import KitLine
    from apps.curation.services import substitute_line

    require_role(request.user, *CURATION)
    line = get_object_or_404(KitLine, pk=pk)
    data = SwapInput(data=request.data)
    data.is_valid(raise_exception=True)
    sku = get_object_or_404(SKU, pk=data.validated_data["sku_id"])
    with transaction.atomic():
        substitute_line(line, sku, actor=request.user, justification=data.validated_data["justification"])
    return Response({"ok": True})
