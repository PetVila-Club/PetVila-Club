"""Critério do rateio fiscal dos boxes e referências fiscais dos produtos (Configurações › Fiscal, 22/12/2026)."""

from __future__ import annotations

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, require_role

from .models import BoxSplit, BoxSplitChange, FiscalDocument, FiscalSettings, SkuFiscalReference


def _review(accountant_name: str, reviewed_on, confirmed: bool) -> str:
    name = (accountant_name or "").strip()
    if not confirmed or not name or reviewed_on is None:
        raise DomainError("Confirme a revisão com a contadora: nome, data e a confirmação.", code="accountant_review_required")
    if reviewed_on > timezone.localdate():
        raise DomainError("A data da revisão com a contadora não pode ser no futuro.")
    return name


@transaction.atomic
def change_criterion(*, actor, criterion: str, justification: str, accountant_name: str, reviewed_on,
                     confirmed: bool) -> BoxSplitChange:
    """Troca o critério. Exige gestor, justificativa e uma revisão nova da contadora; a anterior não serve.

    Vale para notas ainda sem tentativa de emissão: nota autorizada não muda e nota já tentada repete o cálculo dela."""
    require_role(actor, Roles.GESTOR)
    if criterion not in BoxSplit.values:
        raise DomainError("Escolha um dos critérios de rateio.")
    justification = (justification or "").strip()
    if len(justification) < 10:
        raise DomainError("Escreva a justificativa da mudança (pelo menos 10 caracteres).")
    name = _review(accountant_name, reviewed_on, confirmed)
    FiscalSettings.load()
    cfg = FiscalSettings.objects.select_for_update().get(pk=1)
    if cfg.box_split_criterion == criterion:
        raise DomainError("Este já é o critério em uso.")
    change = BoxSplitChange.objects.create(from_criterion=cfg.box_split_criterion, to_criterion=criterion,
                                           justification=justification, accountant_name=name, reviewed_on=reviewed_on,
                                           created_by=actor)
    cfg.box_split_criterion, cfg.updated_by = criterion, actor
    cfg.save(update_fields=["box_split_criterion", "updated_by", "updated_at"])
    audit(actor, "fiscal_box_split_changed", cfg, reason=justification,
          changes={"box_split_criterion": [change.from_criterion, criterion], "accountant": name,
                   "reviewed_on": reviewed_on.isoformat()})
    return change


def current_references(sku_ids) -> dict[int, int]:
    """Referência fiscal em vigor de cada SKU (a mais recente; encerrada não entra)."""
    rows = (SkuFiscalReference.objects.filter(sku_id__in=list(sku_ids)).order_by("sku_id", "-pk").distinct("sku_id")
            .values_list("sku_id", "price_cents"))
    return {sku_id: cents for sku_id, cents in rows if cents}


def kits_without_reference():
    """Linhas de kits fechados, ainda sem nota emitida, que não têm preço de referência."""
    from apps.curation.models import CycleKit, KitLine

    busy = FiscalDocument.objects.filter(
        Q(status__in=(FiscalDocument.Status.PROCESSING, FiscalDocument.Status.CANCELED,
                      FiscalDocument.Status.NOT_REQUIRED))
        | Q(status=FiscalDocument.Status.AUTHORIZED) & ~Q(provider_environment="homologacao"),
        shipment__cycle__isnull=False).values("shipment__cycle_id")
    return (KitLine.objects.filter(status=KitLine.Status.ACTIVE, kit__status=CycleKit.Status.CLOSED)
            .filter(Q(unit_public_cents__isnull=True) | Q(unit_public_cents=0),
                    Q(unit_fiscal_ref_cents__isnull=True) | Q(unit_fiscal_ref_cents=0))
            .exclude(kit__cycle_id__in=busy).exclude(kit__cycle__status__in=("shipped", "delivered", "canceled")))


@transaction.atomic
def set_reference(sku, *, actor, price_cents: int | None, note: str, accountant_name: str, approved_on,
                  confirmed: bool) -> tuple[SkuFiscalReference, int]:
    """Registra (ou encerra, com valor vazio) a referência fiscal de um SKU.

    Devolve também quantos kits fechados foram completados: só entram os que estavam sem referência e sem nota. Valor já
    congelado num kit nunca é trocado."""
    require_role(actor, Roles.GESTOR)
    note = (note or "").strip()
    if len(note) < 10:
        raise DomainError("Explique a base do valor (pelo menos 10 caracteres).")
    if price_cents is not None and price_cents <= 0:
        raise DomainError("O preço de referência precisa ser maior que zero.")
    name = _review(accountant_name, approved_on, confirmed)
    before = current_references([sku.pk]).get(sku.pk)
    if price_cents is None and before is None:
        raise DomainError("Este produto não tem referência fiscal para encerrar.")
    row = SkuFiscalReference.objects.create(sku=sku, price_cents=price_cents, note=note, accountant_name=name,
                                            approved_on=approved_on, created_by=actor)
    audit(actor, "sku_fiscal_reference_set", sku, reason=note,
          changes={"price_cents": [before, price_cents], "accountant": name, "approved_on": approved_on.isoformat()})
    filled = 0
    if price_cents:
        for line in kits_without_reference().filter(sku=sku).select_related("kit__cycle__subscription"):
            line.unit_fiscal_ref_cents = price_cents
            line.save(update_fields=["unit_fiscal_ref_cents"])
            audit(actor, "kit_fiscal_reference_filled", line.kit, reason=note,
                  changes={"sku": sku.code, "unit_fiscal_ref_cents": [None, price_cents]})
            filled += 1
    return row, filled
