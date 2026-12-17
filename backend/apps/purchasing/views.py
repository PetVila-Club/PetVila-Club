"""API do /admin para Compras (Operação › Compras) e Contas a pagar (Financeiro)."""

from __future__ import annotations

import uuid

from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.catalog.models import category_options
from apps.core.exceptions import DomainError
from apps.core.models import AuditLog
from apps.core.services import Roles, audit, has_role, require_role

from . import payables as payables_svc
from . import nfe_pdf, receiving, services
from .nfe_xml import dec
from .models import (Allocation, Destination, GoodsReceipt, Payable, PurchaseInvoice, PurchaseInvoiceItem, Supplier,
                     SupplierProductLink)

MAX_FILES = 20


def _name(user) -> str:
    return (user.full_name or user.email) if user else "Sistema"


def _money_fields(obj, names):
    return {n: getattr(obj, n) for n in names}


def _supplier_dict(s: Supplier, *, full: bool = False) -> dict:
    out = {"id": s.pk, "name": s.display_name, "legal_name": s.legal_name, "trade_name": s.trade_name, "cnpj": s.cnpj,
           "cpf": s.cpf, "city": s.city, "state": s.state, "is_active": s.is_active}
    if full:
        out.update({k: getattr(s, k) for k in ("state_registration", "street", "number", "complement", "district",
                                                 "zip_code", "phone", "email", "contact_name", "payment_terms", "notes")})
    return out


def _invoice_row(inv: PurchaseInvoice) -> dict:
    return {"id": inv.pk, "access_key": inv.access_key, "number": inv.number, "series": inv.series,
            "issued_at": inv.issued_at, "entry_date": inv.entry_date, "created_at": inv.created_at,
            "supplier_id": inv.supplier_id,
            "supplier": inv.supplier.display_name if inv.supplier_id else inv.supplier_data.get("trade_name")
            or inv.supplier_data.get("legal_name", ""),
            "supplier_cnpj": inv.supplier_data.get("cnpj", ""), "total_cents": inv.total_cents,
            "status": inv.status, "status_label": inv.get_status_display(),
            "items": getattr(inv, "n_items", None), "imported_by": _name(inv.imported_by) if inv.imported_by_id else "",
            "error": inv.error[:300], "warnings": len(inv.warnings or []), "source": inv.source}


def _item_dict(i: PurchaseInvoiceItem) -> dict:
    sku = i.sku
    return {
        "id": i.pk, "line": i.line, "supplier_code": i.supplier_code, "description": i.description, "gtin": i.gtin,
        "gtin_raw": (i.taxes or {}).get("gtin_raw", ""), "gtin_tax": i.gtin_tax, "ncm": i.ncm, "cest": i.cest,
        "cfop": i.cfop, "origin": i.origin, "commercial_unit": i.commercial_unit, "quantity": dec(i.quantity),
        "unit_value": dec(i.unit_value), "tax_unit": i.tax_unit,
        "tax_quantity": dec(i.tax_quantity) if i.tax_quantity is not None else None,
        **_money_fields(i, ("total_cents", "discount_cents", "freight_cents", "insurance_cents", "other_cents",
                            "ipi_cents", "ipi_devol_cents", "icms_st_cents", "fcp_st_cents", "ii_cents",
                            "icms_deson_cents", "icms_cents", "pis_cents", "cofins_cents", "allocated_cents", "credit_cents", "effective_total_cents", "effective_unit_cents",
                            "original_unit_cents")),
        "taxes": i.taxes, "lots": i.lots, "action": i.action, "match_method": i.match_method,
        "match_label": i.get_match_method_display() if i.match_method else "",
        "sku": {"id": sku.pk, "code": sku.code, "name": sku.display_name, "purpose": sku.purpose,
                "is_active": sku.is_active and sku.product.is_active, "ncm": sku.ncm, "ncm_status": sku.ncm_status,
                "tracks_lots": sku.tracks_lots} if sku else None,
        "suggestions": i.suggestions, "conversion_factor": dec(i.conversion_factor),
        "billed_units": dec((i.quantity * i.conversion_factor)), "whole_units": services.whole_units(i),
        "received_units": i.received_units, "remaining_units": receiving.remaining_units(i),
        "destination": i.destination, "destination_label": i.get_destination_display(),
        "category_id": i.category_id, "category": i.category.path if i.category_id else "",
        "commercial_name": i.commercial_name, "brand": i.brand,
        "manual_allocation_cents": i.manual_allocation_cents, "pricing": i.pricing, "issues": i.issues,
        "level": "danger" if any(x["level"] == "danger" for x in i.issues) else
                 "warn" if any(x["level"] == "warn" for x in i.issues) else "ok",
    }


def _summary(inv: PurchaseInvoice, items: list[PurchaseInvoiceItem]) -> dict:
    active = [i for i in items if i.action != "ignore"]
    return {
        "items": len(items), "new": sum(i.action == "create" for i in items),
        "existing": sum(i.action == "link" for i in items), "ignored": sum(i.action == "ignore" for i in items),
        "with_issues": sum(any(x["level"] in ("danger", "warn") for x in i.issues) for i in active),
        "blocking": sum(any(x["level"] == "danger" for x in i.issues) for i in active),
        "to_boxes": sum(i.destination in ("box", "store_box", "members") for i in active),
        "to_store": sum(i.destination in ("store", "store_box", "members") for i in active),
        "operational": sum(i.destination in ("operational", "promo", "internal") for i in active),
        "fiscal_pending": sum(any(x["key"] in ("no_ncm", "ncm_divergent", "cest_divergent") for x in i.issues)
                              for i in active),
        "pricing_pending": sum(bool((i.pricing or {}).get("pending")) for i in active),
        "units": sum((services.whole_units(i) or 0) for i in active),
        "received_units": sum(i.received_units for i in active),
    }


def _invoice_detail(inv: PurchaseInvoice, user) -> dict:
    from apps.inventory.models import StockMovement

    items = list(inv.items.select_related("sku__product", "category").order_by("line"))
    receipts = []
    for r in inv.receipts.prefetch_related("lines__sku").order_by("-created_at"):
        receipts.append({"id": r.pk, "status": r.status, "status_label": r.get_status_display(), "received_on": r.received_on,
                         "actor": _name(r.actor), "created_at": r.created_at, "notes": r.notes,
                         "reversed_at": r.reversed_at, "reversal_reason": r.reversal_reason,
                         "lines": [{"sku": ln.sku.code, "name": ln.sku.display_name, "units": ln.units,
                                    "unit_cost_cents": ln.unit_cost_cents, "lot_code": ln.lot_code,
                                    "expires_on": ln.expires_on, "divergence_note": ln.divergence_note}
                                   for ln in r.lines.all()]})
    receipt_ids = [str(r["id"]) for r in receipts]
    movements = [{"id": m.pk, "kind": m.get_kind_display(), "sku": m.sku.code, "quantity": m.quantity,
                  "unit_cost_cents": m.unit_cost_cents, "created_at": m.created_at, "reason": m.reason}
                 for m in StockMovement.objects.filter(reference_type="purchasing.GoodsReceipt",
                                                       reference_id__in=receipt_ids).select_related("sku")
                 .order_by("-created_at")] if receipt_ids else []
    history = [{"action": a.action, "actor": _name(a.actor), "at": a.created_at, "reason": a.reason, "changes": a.changes}
               for a in AuditLog.objects.filter(object_type="purchasing.PurchaseInvoice", object_id=str(inv.pk))
               .select_related("actor").order_by("-created_at")[:100]]
    return {
        **_invoice_row(inv), "model": inv.model, "nature_of_operation": inv.nature_of_operation,
        "protocol": inv.protocol, "authorized_at": inv.authorized_at, "environment": inv.environment,
        "supplier_data": inv.supplier_data, "recipient_document": inv.recipient_document,
        **_money_fields(inv, ("products_cents", "discount_cents", "freight_cents", "insurance_cents", "other_cents",
                              "ipi_cents", "ipi_devol_cents", "icms_st_cents", "fcp_st_cents", "icms_deson_cents",
                              "icms_cents", "pis_cents", "cofins_cents", "ii_cents", "extra_freight_cents", "extra_other_cents")),
        "payment": inv.payment, "additional_info": inv.additional_info, "allocation_method": inv.allocation_method,
        "costing": inv.costing, "warnings": inv.warnings, "error": inv.error, "attempts": inv.attempts,
        "approved_by": _name(inv.approved_by) if inv.approved_by_id else "", "approved_at": inv.approved_at,
        "canceled_reason": inv.canceled_reason, "xml_size": inv.xml_size, "has_pdf": bool(inv.pdf_content), "has_xml": bool(inv.xml_content), "is_locked": inv.is_locked,
        "summary": _summary(inv, items), "lines": [_item_dict(i) for i in items], "receipts": receipts,
        "movements": movements,
        "payables": [payables_svc.payable_dict(p) for p in inv.payables.select_related("supplier", "invoice")],
        "history": history,
        "can": {"edit": has_role(user, *services.IMPORT_ROLES) and not inv.is_locked,
                "approve": has_role(user, *services.IMPORT_ROLES),
                "receive": has_role(user, *services.RECEIVE_ROLES),
                # Nota aprovada também pode ser cancelada, depois de estornar recebimentos e reabrir contas pagas.
                "edit_issued_at": has_role(user, *services.IMPORT_ROLES) and services.can_edit_issued_at(inv),
                "cancel": has_role(user, *services.IMPORT_ROLES) and inv.status != PurchaseInvoice.Status.CANCELED,
                "cancel_blocker": _cancel_blocker(inv)},
    }


def _cancel_blocker(inv: PurchaseInvoice) -> str:
    """O que impede cancelar a nota agora (mesmas regras de services.cancel), em texto para a tela."""
    if inv.receipts.filter(status="posted").exists():
        return "Estorne os recebimentos na aba Recebimento antes de cancelar."
    if inv.payables.filter(status=Payable.Status.PAID).exists():
        return "A nota tem conta paga: reabra em Financeiro › Contas a pagar antes de cancelar."
    return ""


# ---------------------------------------------------------------- notas


@api_view(["GET", "POST"])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def invoices(request):
    require_role(request.user, *services.READ_ROLES)
    if request.method == "POST":
        files = request.FILES.getlist("xml") or request.FILES.getlist("file")
        if not files:
            raise DomainError("Envie o XML ou o PDF (DANFE) da nota.")
        if len(files) > MAX_FILES:
            raise DomainError(f"Envie até {MAX_FILES} arquivos por vez.")
        results = []
        for f in files:
            try:
                inv = services.import_xml(f.read(nfe_pdf.MAX_PDF_BYTES + 1), request.user, filename=f.name)
                results.append({"file": f.name, "ok": inv.status != PurchaseInvoice.Status.ERROR, "invoice_id": inv.pk,
                                "status": inv.status, "number": inv.number, "error": inv.error[:300]})
            except DomainError as exc:
                results.append({"file": f.name, "ok": False, "error": exc.message, "code": exc.code,
                                "invoice_id": exc.data.get("invoice_id")})
        status = 201 if any(r["ok"] for r in results) else 400
        if len(files) == 1 and not results[0]["ok"] and results[0].get("code"):
            return Response({"detail": results[0]["error"], "code": results[0]["code"], "results": results},
                            status=409 if results[0]["code"] == "duplicate_invoice" else 400)
        return Response({"results": results}, status=status)
    qs = (PurchaseInvoice.objects.select_related("supplier", "imported_by").defer("xml_content", "pdf_content")
          .annotate(n_items=Count("items")))
    p = request.query_params
    if p.get("status") == "all":
        pass
    elif p.get("status"):
        qs = qs.filter(status=p["status"])
    else:
        # Lista padrão: nota cancelada sai da vista (continua guardada; filtro "Cancelada" ou "Todas, com canceladas").
        qs = qs.exclude(status=PurchaseInvoice.Status.CANCELED)
    if p.get("supplier"):
        qs = qs.filter(supplier_id=p["supplier"])
    if p.get("q"):
        q = p["q"].strip()
        qs = qs.filter(Q(number__icontains=q) | Q(access_key__icontains=q) | Q(supplier__legal_name__icontains=q)
                       | Q(supplier__trade_name__icontains=q))
    if p.get("from") and parse_date(p["from"]):
        qs = qs.filter(issued_at__date__gte=parse_date(p["from"]))
    if p.get("to") and parse_date(p["to"]):
        qs = qs.filter(issued_at__date__lte=parse_date(p["to"]))
    counts = dict(PurchaseInvoice.objects.values_list("status").annotate(n=Count("id")))
    return Response({
        "invoices": [_invoice_row(i) for i in qs.order_by("-created_at")[:300]],
        "status_counts": counts,
        "statuses": [{"value": v, "label": label} for v, label in PurchaseInvoice.Status.choices],
        "suppliers": [{"id": s.pk, "name": s.display_name} for s in Supplier.objects.order_by("trade_name", "legal_name")],
        "can_import": has_role(request.user, *services.IMPORT_ROLES),
        "company_document": services.company_document(),
    })


@api_view(["GET", "PATCH"])
def invoice_detail(request, pk: int):
    require_role(request.user, *services.READ_ROLES)
    inv = get_object_or_404(PurchaseInvoice.objects.select_related("supplier", "imported_by", "approved_by"), pk=pk)
    if request.method == "PATCH":
        services.update_invoice(inv, request.data, request.user)
        inv.refresh_from_db()
    return Response({**_invoice_detail(inv, request.user), "options": _options()})


def _options() -> dict:
    return {
        # "Só box" não é oferecido: produto do box também é vendido na loja (13/12/2026).
        "destinations": [{"value": v, "label": label} for v, label in Destination.choices if v != Destination.BOX],
        "allocations": [{"value": v, "label": label} for v, label in Allocation.choices],
        "actions": [{"value": v, "label": label} for v, label in PurchaseInvoiceItem.Action.choices],
        # Categoria única (14/12/2026): Departamento › Subcategoria, uma lista só.
        "categories": [{**c, "is_kit": bool(c["boxes"])} for c in category_options()],
    }


@api_view(["POST"])
def invoice_action(request, pk: int, verb: str):
    inv = get_object_or_404(PurchaseInvoice, pk=pk)
    data = request.data
    if verb == "reprocess":
        inv = services.reprocess(inv, request.user)
    elif verb == "approve":
        inv = services.approve(inv, request.user)
    elif verb == "cancel":
        inv = services.cancel(inv, request.user, data.get("reason", ""))
    elif verb == "proposals":
        services.generate_proposals(inv, request.user)
    elif verb == "create-supplier":
        services.create_supplier_from_invoice(inv, request.user)
    elif verb == "bulk":
        services.bulk_update(inv, [int(x) for x in data.get("items") or []], data.get("changes") or {}, request.user)
    elif verb == "receive":
        receiving.receive(inv, data.get("lines") or [], request.user, key=data.get("key") or uuid.uuid4().hex,
                          received_on=parse_date(str(data.get("received_on") or "")), notes=str(data.get("notes") or ""))
    else:
        raise DomainError("Ação desconhecida.")
    inv.refresh_from_db()
    return Response({**_invoice_detail(inv, request.user), "options": _options()})


@api_view(["PATCH"])
def invoice_item(request, pk: int):
    item = get_object_or_404(PurchaseInvoiceItem.objects.select_related("invoice"), pk=pk)
    services.update_item(item, request.data, request.user)
    inv = item.invoice
    services.analyze(inv, keep_choices=True)
    inv.refresh_from_db()
    return Response({**_invoice_detail(inv, request.user), "options": _options()})


@api_view(["GET"])
def invoice_xml(request, pk: int):
    require_role(request.user, *services.READ_ROLES)
    inv = get_object_or_404(PurchaseInvoice, pk=pk)
    as_pdf = request.query_params.get("format") == "pdf" or (inv.source == "pdf" and not inv.xml_content)
    if as_pdf and inv.pdf_content:
        audit(request.user, "purchase_invoice_xml_downloaded", inv, reason="pdf")
        resp = HttpResponse(bytes(inv.pdf_content), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="DANFE{inv.access_key}.pdf"'
        resp["X-Content-Type-Options"] = "nosniff"
        return resp
    if not inv.xml_content:
        raise DomainError("Arquivo da nota não guardado.")
    audit(request.user, "purchase_invoice_xml_downloaded", inv)
    resp = HttpResponse(inv.xml_content, content_type="application/xml; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="NFe{inv.access_key}.xml"'
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


@api_view(["POST"])
def receipt_reverse(request, pk: int):
    receipt = get_object_or_404(GoodsReceipt, pk=pk)
    receiving.reverse(receipt, request.user, request.data.get("reason", ""))
    inv = receipt.invoice
    inv.refresh_from_db()
    return Response({**_invoice_detail(inv, request.user), "options": _options()})


@api_view(["GET"])
def sku_search(request):
    require_role(request.user, *services.READ_ROLES)
    return Response({"results": services.find_skus(request.query_params.get("q", ""))})


# ---------------------------------------------------------------- fornecedores

SUPPLIER_FIELDS = ("legal_name", "trade_name", "cnpj", "cpf", "state_registration", "street", "number", "complement",
                   "district", "city", "state", "zip_code", "phone", "email", "contact_name", "payment_terms", "notes",
                   "is_active")


def _save_supplier(s: Supplier, data: dict, user) -> Supplier:
    from .nfe_xml import digits

    changes = {}
    for k in SUPPLIER_FIELDS:
        if k not in data:
            continue
        v = data[k]
        if k == "is_active":
            v = bool(v)
        else:
            v = str(v or "").strip()
            if k in ("cnpj", "cpf", "zip_code", "phone"):
                v = digits(v)
            field = Supplier._meta.get_field(k)
            v = v[:field.max_length] if getattr(field, "max_length", None) else v
        if k == "cnpj":
            if v and len(v) != 14:
                raise DomainError("CNPJ precisa ter 14 dígitos.")
            v = v or None
            if v and Supplier.objects.filter(cnpj=v).exclude(pk=s.pk).exists():
                raise DomainError("Já existe fornecedor com este CNPJ.")
        if getattr(s, k) != v:
            changes[k] = v
            setattr(s, k, v)
    if not s.legal_name:
        raise DomainError("Informe a razão social.")
    s.save()
    if changes:
        audit(user, "supplier_saved", s, changes={k: str(v) for k, v in changes.items()})
    return s


@api_view(["GET", "POST"])
def suppliers(request):
    require_role(request.user, *services.READ_ROLES)
    if request.method == "POST":
        require_role(request.user, *services.IMPORT_ROLES)
        s = _save_supplier(Supplier(), request.data, request.user)
        return Response(_supplier_dict(s, full=True), status=201)
    qs = Supplier.objects.annotate(
        n_invoices=Count("invoices", filter=~Q(invoices__status="canceled"), distinct=True),
        total=Sum("invoices__total_cents", filter=~Q(invoices__status__in=["canceled", "error"])),
    )
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(legal_name__icontains=q) | Q(trade_name__icontains=q) | Q(cnpj__icontains=q))
    open_by = dict(Payable.objects.filter(status="open").values_list("supplier_id").annotate(v=Sum("amount_cents")))
    rows = [{**_supplier_dict(s), "invoices": s.n_invoices, "purchased_cents": s.total or 0,
             "open_payables_cents": open_by.get(s.pk, 0), "payment_terms": s.payment_terms}
            for s in qs.order_by("trade_name", "legal_name")]
    return Response({"suppliers": rows, "can_edit": has_role(request.user, *services.IMPORT_ROLES)})


@api_view(["GET", "PATCH"])
def supplier_detail(request, pk: int):
    require_role(request.user, *services.READ_ROLES)
    s = get_object_or_404(Supplier, pk=pk)
    if request.method == "PATCH":
        require_role(request.user, *services.IMPORT_ROLES)
        _save_supplier(s, request.data, request.user)
    links = [{"id": ln.pk, "supplier_code": ln.supplier_code, "gtin": ln.gtin, "description": ln.description,
              "sku_id": ln.sku_id, "sku_code": ln.sku.code, "sku_name": ln.sku.display_name,
              "conversion_factor": dec(ln.conversion_factor), "last_cost_cents": ln.last_cost_cents}
             for ln in SupplierProductLink.objects.filter(supplier=s).select_related("sku__product")]
    invs = [_invoice_row(i) for i in s.invoices.defer("xml_content", "pdf_content").annotate(n_items=Count("items"))
            .order_by("-issued_at")[:100]]
    pays = [payables_svc.payable_dict(p) for p in s.payables.select_related("invoice").order_by("due_date")[:200]]
    return Response({**_supplier_dict(s, full=True), "links": links, "invoices": invs, "payables": pays,
                     "can_edit": has_role(request.user, *services.IMPORT_ROLES)})


@api_view(["DELETE"])
def supplier_link(request, pk: int):
    require_role(request.user, *services.IMPORT_ROLES)
    link = get_object_or_404(SupplierProductLink, pk=pk)
    audit(request.user, "supplier_link_removed", link.supplier,
          changes={"codigo": link.supplier_code, "sku": link.sku.code})
    link.delete()
    return Response(status=204)


# ---------------------------------------------------------------- contas a pagar


@api_view(["GET", "POST"])
def payables(request):
    require_role(request.user, Roles.GESTOR, Roles.FINANCEIRO)
    if request.method == "POST":
        p = payables_svc.create_manual(request.data, request.user)
        return Response(payables_svc.payable_dict(p), status=201)
    qs = Payable.objects.select_related("supplier", "invoice")
    f = request.query_params.get("status") or "open"
    if f in Payable.Status.values:
        qs = qs.filter(status=f)
    if request.query_params.get("supplier"):
        qs = qs.filter(supplier_id=request.query_params["supplier"])
    rows = list(qs.order_by("due_date", "id")[:500])
    every = list(Payable.objects.all())
    return Response({"payables": [payables_svc.payable_dict(p) for p in rows], "summary": payables_svc.summary(every),
                     "kinds": [{"value": v, "label": label} for v, label in Payable.Kind.choices],
                     "suppliers": [{"id": s.pk, "name": s.display_name} for s in Supplier.objects.all()]})


@api_view(["POST"])
def payable_action(request, pk: int, verb: str):
    p = payables_svc.act(get_object_or_404(Payable, pk=pk), verb, request.data, request.user)
    return Response(payables_svc.payable_dict(p))
