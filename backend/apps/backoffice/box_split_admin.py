"""Configurações › Fiscal no /admin: rateio dos boxes, referências fiscais e a prévia do rateio na Expedição."""

from __future__ import annotations

from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import Roles, has_role, require_role
from apps.fiscal import box_split, calculation, focusnfe
from apps.fiscal.models import BoxSplit, BoxSplitChange, FiscalDocument, FiscalSettings, SkuFiscalReference

READ_ROLES = (Roles.GESTOR, Roles.FINANCEIRO)
PREVIEW_ROLES = (Roles.GESTOR, Roles.FINANCEIRO, Roles.OPERACAO)
HISTORY_LIMIT = 50


class ReviewInput(serializers.Serializer):
    accountant_name = serializers.CharField(max_length=120, allow_blank=True, default="")
    reviewed_on = serializers.DateField(allow_null=True, default=None)
    confirmed = serializers.BooleanField(default=False)


class CriterionInput(ReviewInput):
    criterion = serializers.CharField(max_length=12)
    justification = serializers.CharField(max_length=2000, allow_blank=True, default="")


class ReferenceInput(ReviewInput):
    sku_code = serializers.CharField(max_length=40)
    price_cents = serializers.IntegerField(allow_null=True, max_value=100_000_000)
    note = serializers.CharField(max_length=2000, allow_blank=True, default="")


def _name(user) -> str | None:
    return (user.full_name or user.email) if user else None


def _products() -> list[dict]:
    """Produtos que podem ir no box e não têm preço público, mais os que já têm referência ou estão travando um kit."""
    from apps.catalog.models import BOX_PURPOSES, SKU

    waiting: dict[int, int] = {}
    for sku_id in box_split.kits_without_reference().values_list("sku_id", flat=True):
        waiting[sku_id] = waiting.get(sku_id, 0) + 1
    no_price = Q(purpose__in=("box", "members")) | Q(price_cents__isnull=True) | Q(price_cents=0)
    skus = (SKU.objects.filter(Q(no_price, is_active=True, product__is_active=True, purpose__in=BOX_PURPOSES,
                                 product__is_recurring_food=False)
                               | Q(pk__in=waiting) | Q(fiscal_references__isnull=False))
            .select_related("product").distinct().order_by("product__name", "code"))
    skus = list(skus)
    latest = {r.sku_id: r for r in SkuFiscalReference.objects.filter(sku__in=skus).order_by("sku_id", "-pk")
              .distinct("sku_id").select_related("created_by")}
    out = []
    for sku in skus:
        ref = latest.get(sku.pk)
        public = sku.purpose in ("store", "store_box") and bool(sku.price_cents)
        out.append({"sku_id": sku.pk, "sku_code": sku.code, "name": sku.display_name, "purpose": sku.purpose,
                    "purpose_label": sku.get_purpose_display(), "has_public_price": public,
                    "reference_cents": ref.price_cents if ref else None, "waiting_kits": waiting.get(sku.pk, 0),
                    "note": ref.note if ref else "", "accountant_name": ref.accountant_name if ref else "",
                    "approved_on": ref.approved_on if ref else None, "created_at": ref.created_at if ref else None,
                    "created_by": _name(ref.created_by) if ref else None})
    return out


def _overview(user) -> dict:
    cfg = FiscalSettings.load()
    changes = BoxSplitChange.objects.select_related("created_by")[:HISTORY_LIMIT]
    refs = SkuFiscalReference.objects.select_related("sku__product", "created_by")[:HISTORY_LIMIT]
    return {
        "criterion": cfg.box_split_criterion,
        "options": [{"value": v, "label": label} for v, label in BoxSplit.choices],
        "history": [{"id": c.pk, "from_label": c.get_from_criterion_display(), "to_label": c.get_to_criterion_display(),
                     "justification": c.justification, "accountant_name": c.accountant_name, "reviewed_on": c.reviewed_on,
                     "created_by": _name(c.created_by), "created_at": c.created_at} for c in changes],
        "products": _products(),
        "reference_history": [{"id": r.pk, "sku_code": r.sku.code, "name": r.sku.display_name, "price_cents": r.price_cents,
                               "note": r.note, "accountant_name": r.accountant_name, "approved_on": r.approved_on,
                               "created_by": _name(r.created_by), "created_at": r.created_at} for r in refs],
        "can_edit": has_role(user, Roles.GESTOR),
    }


@api_view(["GET", "POST"])
def fiscal_box_split(request):
    require_role(request.user, *READ_ROLES)
    if request.method == "POST":
        require_role(request.user, Roles.GESTOR)
        data = CriterionInput(data=request.data)
        data.is_valid(raise_exception=True)
        box_split.change_criterion(actor=request.user, **data.validated_data)
    return Response(_overview(request.user))


@api_view(["POST"])
def fiscal_reference(request):
    from apps.catalog.models import SKU

    require_role(request.user, Roles.GESTOR)
    data = ReferenceInput(data=request.data)
    data.is_valid(raise_exception=True)
    v = data.validated_data
    sku = SKU.objects.filter(code__iexact=v.pop("sku_code").strip()).first()
    if sku is None:
        raise DomainError("Produto não encontrado por este código (SKU).")
    _, filled = box_split.set_reference(sku, actor=request.user, approved_on=v.pop("reviewed_on"), **v)
    return Response({**_overview(request.user), "filled_kits": filled})


@api_view(["GET"])
def fiscal_split_preview(request, pk: int):
    """Rateio da nota: o que já foi usado na emissão ou, antes dela, o que seria usado agora. Só consulta."""
    require_role(request.user, *PREVIEW_ROLES)
    doc = get_object_or_404(FiscalDocument.objects.select_related("shipment__cycle", "shipment__order"), pk=pk)
    if doc.shipment.kind != "kit" or not doc.shipment.cycle_id:
        raise DomainError("Só a nota de box tem rateio.")
    # Pendente, rejeitada ou autorizada só em teste com a loja já em produção: ainda vai sair uma nota.
    env = focusnfe.environment()
    open_ = doc.status in ("pending", "rejected") or (doc.status == "authorized" and doc.is_test and env == "producao")
    if open_:
        data, _, base = calculation.for_issue(doc, env)
    else:
        base = calculation.previous(doc, doc.provider_environment) if doc.provider_environment else None
        data = base.data if base else None
    out = {"issued": not open_, "calculation": None, "other": None,
           "record": {"attempt": base.attempt, "created_at": base.created_at} if base else None}
    if data is None:
        return Response(out)  # nota de antes do registro ou lançada à mão: não recalcula
    show_cost = has_role(request.user, *READ_ROLES)
    lines = [{k: v for k, v in row.items() if show_cost or k not in ("cost_cents", "weight")} for row in data["lines"]]
    out["calculation"] = {**data, "lines": lines, "criterion_label": BoxSplit(data["criterion"]).label}
    if open_ and show_cost:
        other = BoxSplit.COST if data["criterion"] == BoxSplit.REFERENCE else BoxSplit.REFERENCE
        sim = calculation.compute(doc, criterion=other)
        out["other"] = {"criterion": other, "criterion_label": other.label, "missing": sim["missing"],
                        "cents": [row["cents"] for row in sim["lines"]]}
    return Response(out)
