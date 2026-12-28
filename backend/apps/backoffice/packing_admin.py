"""Embalagens de expedição, Conferência de expedição e etiquetas no /admin (seção Expedição)."""

from __future__ import annotations

from decimal import Decimal

from django.db.models import Count, ProtectedError, Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.catalog.models import SKU, STORE_PURPOSES
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, has_role, require_role
from apps.logistics import conference, labels, packing
from apps.logistics.models import Shipment, ShipmentLabel, ShippingPackage

VIEW = (Roles.GESTOR, Roles.OPERACAO, Roles.FINANCEIRO)
EDIT = (Roles.GESTOR, Roles.OPERACAO)
SUPPLY_PURPOSES = ("operational", "promo", "internal")
REFUND = (Roles.GESTOR, Roles.FINANCEIRO)


# ---------------------------------------------------------------- embalagens


class PackageSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    supply_name = serializers.CharField(source="supply_sku.display_name", default=None, read_only=True)
    uses = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = ShippingPackage
        fields = ["id", "name", "code", "kind", "kind_label", "weight_g", "inner_length_cm", "inner_width_cm",
                  "inner_height_cm", "outer_length_cm", "outer_width_cm", "outer_height_cm", "max_weight_g", "cost_cents",
                  "needs_protection", "protection_weight_g", "protection_cost_cents", "protection_clearance_cm",
                  "supply_sku", "supply_name", "is_active", "uses", "updated_at"]
        read_only_fields = ["updated_at"]

    def validate_code(self, value):
        value = value.strip().upper()
        if ShippingPackage.objects.filter(code__iexact=value).exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError("Já existe uma embalagem com este código.")
        return value

    def validate(self, attrs):
        def get(field):
            return attrs.get(field, getattr(self.instance, field, None))

        errors = {}
        for side, name in (("length", "comprimento"), ("width", "largura"), ("height", "altura")):
            inner, outer = get(f"inner_{side}_cm"), get(f"outer_{side}_cm")
            if not inner or inner <= 0:
                errors[f"inner_{side}_cm"] = [f"Informe a medida interna: {name}."]
            elif not outer or outer < inner:
                errors[f"outer_{side}_cm"] = [f"A medida externa ({name}) não pode ser menor que a interna."]
        if not get("weight_g"):
            errors["weight_g"] = ["Pese a embalagem vazia e informe o peso."]
        if not get("max_weight_g"):
            errors["max_weight_g"] = ["Informe quanto peso a embalagem aguenta."]
        if errors:
            raise serializers.ValidationError(errors)
        supply = get("supply_sku")
        if supply is not None and supply.purpose not in SUPPLY_PURPOSES:
            raise serializers.ValidationError({"supply_sku": ["Vincule um insumo, não um produto de venda."]})
        return attrs


def _package_queryset():
    return ShippingPackage.objects.select_related("supply_sku__product").annotate(
        uses=Count("volumes", filter=Q(volumes__shipment__packing_confirmed_at__isnull=False))).order_by(
            "-is_active", "kind", "name", "pk")


@api_view(["GET", "POST"])
def packages(request):
    require_role(request.user, *VIEW)
    if request.method == "POST":
        require_role(request.user, *EDIT)
        data = PackageSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        package = data.save()
        audit(request.user, "package_created", package, changes={"code": package.code})
        return Response(PackageSerializer(package).data, status=201)
    gaps = [sku for sku in _store_skus() if sku.missing_logistics()]
    return Response({
        "packages": PackageSerializer(_package_queryset(), many=True).data,
        "kinds": [{"value": k, "label": v} for k, v in ShippingPackage.Kind.choices],
        "supplies": [{"id": s.pk, "code": s.code, "name": s.display_name}
                     for s in SKU.objects.filter(purpose__in=SUPPLY_PURPOSES).select_related("product").order_by("code")],
        "gaps": [{"id": s.pk, "product_id": s.product_id, "code": s.code, "name": s.display_name,
                  "missing": s.missing_logistics()} for s in gaps],
        "products": [{"sku_id": s.pk, "code": s.code, "name": s.display_name} for s in _store_skus()],
        "can_edit": has_role(request.user, *EDIT)})


def _store_skus():
    return list(SKU.objects.filter(is_active=True, product__is_active=True, purpose__in=STORE_PURPOSES)
                .select_related("product").order_by("product__name", "code"))


@api_view(["GET", "PATCH", "DELETE"])
def package_detail(request, pk: int):
    require_role(request.user, *VIEW)
    package = get_object_or_404(_package_queryset(), pk=pk)
    if request.method == "GET":
        return Response(PackageSerializer(package).data)
    require_role(request.user, *EDIT)
    if request.method == "DELETE":
        if package.volumes.exists():
            raise DomainError(f"{package.name} já foi usada em envios. Desative em vez de excluir.")
        audit(request.user, "package_deleted", package, changes={"code": package.code})
        try:
            package.delete()
        except ProtectedError as exc:
            raise DomainError(f"{package.name} está em uso. Desative em vez de excluir.") from exc
        return Response(status=204)
    before = PackageSerializer(package).data
    data = PackageSerializer(package, data=request.data, partial=True)
    data.is_valid(raise_exception=True)
    package = data.save()
    after = PackageSerializer(package).data
    audit(request.user, "package_changed", package,
          changes={k: [str(before[k]), str(after[k])] for k in after if k != "updated_at" and before[k] != after[k]})
    return Response(after)


@api_view(["POST"])
def simulate(request):
    """Mostra a embalagem que o motor escolhe para um carrinho, sem cotar nem gravar."""
    require_role(request.user, *VIEW)
    items = []
    for row in request.data.get("items") or []:
        quantity = int(row.get("quantity") or 0)
        if not 1 <= quantity <= 200:
            raise DomainError("Quantidade entre 1 e 200.")
        items.append((get_object_or_404(SKU.objects.select_related("product"), pk=row.get("sku_id")), quantity))
    if not items:
        raise DomainError("Escolha ao menos um produto.")
    return Response({"plans": [p.as_dict() for p in packing.compositions(items, limit=3)]})


# ---------------------------------------------------------------- conferência


def conference_data(shipment: Shipment, user) -> dict | None:
    """Resumo da conferência para o detalhe do envio. None no box e na ração recorrente."""
    if not labels.needs_conference(shipment):
        return None
    editable = (has_role(user, *EDIT) and shipment.status in ("pending", "picking", "divergent", "checked")
                and shipment.order.status not in ("pending_payment", "canceled", "refunded")
                and not labels.active_labels(shipment) and not shipment.label_registered_at)
    by = shipment.packing_confirmed_by
    return {
        "confirmed_at": shipment.packing_confirmed_at,
        "confirmed_by": (by.full_name or by.email) if by else None,
        "estimate": shipment.packing_estimate, "volumes": conference.confirmed_volumes(shipment),
        "freight_cents": shipment.packing_quote_cents, "service_id": shipment.label_service_id,
        "service": f"{shipment.carrier} {shipment.service}".strip() if shipment.label_external_id else shipment.service,
        "charged_cents": shipment.order.shipping_cents if not shipment.resend_of_id else 0,
        "can_edit": editable, "reissue": shipment.labels.filter(canceled_at__isnull=False).exists(),
        "costs": conference.costs(shipment),
    }


@api_view(["GET", "POST"])
def shipment_packing(request, pk: int):
    """GET: dados para montar a tela. POST {action: quote|confirm|reopen}."""
    require_role(request.user, *VIEW)
    shipment = get_object_or_404(Shipment.objects.select_related("order", "user"), pk=pk)
    if not labels.needs_conference(shipment):
        raise DomainError("A Conferência de expedição vale para pedidos da loja.")
    if request.method == "GET":
        items: dict[int, dict] = {}
        for line in shipment.lines.select_related("sku__product"):
            row = items.setdefault(line.sku_id, {
                "sku_id": line.sku_id, "code": line.sku_code, "name": line.product_name, "quantity": 0,
                "weight_g": line.sku.weight_g, "missing": line.sku.missing_logistics()})
            row["quantity"] += line.quantity
        suggested = conference.suggestion(shipment)
        used = {v["package_id"] for v in conference.confirmed_volumes(shipment)}
        return Response({
            **conference_data(shipment, request.user), "items": list(items.values()), "suggestion": suggested,
            "packages": PackageSerializer(_package_queryset().filter(Q(is_active=True) | Q(pk__in=used)), many=True).data})
    require_role(request.user, *EDIT)
    action, d = request.data.get("action"), request.data
    if action == "quote":
        return Response(conference.preview(shipment, d.get("volumes"), d.get("service_id")))
    if action == "confirm":
        shipment = conference.confirm(shipment, d.get("volumes"), actor=request.user, service_id=d.get("service_id"),
                                      accept_changes=d.get("accept_changes") is True, expected_cents=d.get("expected_cents"))
    elif action == "reopen":
        shipment = conference.reopen(shipment, actor=request.user)
    else:
        raise DomainError("Ação desconhecida.")
    return Response(conference_data(shipment, request.user))


# ---------------------------------------------------------------- etiquetas


def label_row(label: ShipmentLabel) -> dict:
    def person(user):
        return (user.full_name or user.email) if user else None

    status = {"": "No carrinho", "pending": "No carrinho", "released": "Paga", "paid": "Paga", "generated": "Emitida",
              "received": "Recebida no posto", "posted": "Postada", "delivered": "Entregue", "canceled": "Cancelada",
              "undelivered": "Não entregue", "paused": "Pausada", "suspended": "Suspensa"}
    waiting = label.cancel_requested_at and not label.canceled_at
    volume = label.package or {}
    return {
        "id": label.pk, "shipment_id": label.shipment_id, "shipment_number": label.shipment.number,
        "order_number": label.shipment.order.number if label.shipment.order_id else
        label.shipment.cycle.code if label.shipment.cycle_id else "",
        "volume": label.volume_position, "external_id": label.external_id, "status": label.external_status,
        "status_label": "Cancelamento aguardando confirmação" if waiting else
        status.get(label.external_status, label.external_status),
        "carrier": label.carrier, "service": label.service, "cost_cents": label.cost_cents,
        "adjustment_cents": label.adjustment_cents, "adjustment_note": label.adjustment_note,
        "total_cents": label.total_cents, "commercial": label.commercial, "tracking_code": label.tracking_code,
        "tracking_url": label.tracking_url, "print_url": label.print_url if not label.canceled_at else "",
        "weight_kg": volume.get("weight"), "created_at": label.created_at, "created_by": person(label.created_by),
        "issued_at": label.issued_at, "active": label.canceled_at is None,
        "cancel_requested_at": label.cancel_requested_at, "canceled_at": label.canceled_at,
        "canceled_by": person(label.canceled_by), "cancel_reason": label.cancel_reason,
        "refund_status": label.refund_status, "refund_label": label.get_refund_status_display(),
        "refund_cents": label.refund_cents, "refund_at": label.refund_at, "refund_by": person(label.refund_by),
    }


def label_rows(shipment: Shipment) -> list[dict]:
    return [label_row(x) for x in shipment.labels.select_related("created_by", "canceled_by", "refund_by",
                                                                 "shipment__order", "shipment__cycle")]


@api_view(["GET"])
def labels_list(request):
    require_role(request.user, *VIEW)
    refund, status = ShipmentLabel.Refund, request.query_params.get("status") or ""
    qs = ShipmentLabel.objects.select_related("shipment__order", "shipment__cycle", "created_by", "canceled_by", "refund_by")
    rows = {"active": qs.filter(canceled_at__isnull=True), "canceled": qs.filter(canceled_at__isnull=False),
            "refund_pending": qs.filter(refund_status=refund.PENDING)}.get(status, qs)
    query = (request.query_params.get("q") or "").strip()
    if query:
        rows = rows.filter(Q(external_id__icontains=query) | Q(tracking_code__icontains=query)
                           | Q(shipment__order__number__icontains=query))
    pending = list(qs.filter(refund_status=refund.PENDING))
    return Response({
        "rows": [label_row(x) for x in rows[:300]],
        "totals": {"refund_pending": len(pending), "refund_pending_cents": sum(x.refund_cents for x in pending),
                   "waiting_cancel": qs.filter(cancel_requested_at__isnull=False, canceled_at__isnull=True).count()},
        "can_refund": has_role(request.user, *REFUND)})


@api_view(["POST"])
def label_action(request, pk: int, verb: str):
    label = get_object_or_404(ShipmentLabel.objects.select_related("shipment"), pk=pk)
    if verb in ("refund-confirm", "refund-deny"):
        cents = request.data.get("cents")
        label = labels.resolve_refund(label, actor=request.user, confirmed=verb == "refund-confirm",
                                      cents=int(cents) if cents not in (None, "") else None)
    elif verb == "adjust":
        label = labels.adjust_cost(label, actor=request.user, cents=int(Decimal(str(request.data.get("cents") or 0))),
                                   note=str(request.data.get("note") or ""))
    elif verb == "print":
        from apps.logistics import printing

        require_role(request.user, *EDIT)
        printing.enqueue(label.shipment, source="manual", actor=request.user, label=label)
    else:
        raise DomainError("Ação desconhecida.")
    return Response(label_row(label))
