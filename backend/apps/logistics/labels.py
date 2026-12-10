"""Etiqueta pelo Melhor Envio: comprar, imprimir, cancelar e acompanhar o rastreio de uma expedição.

Compra em etapas (carrinho → pagamento com o saldo da carteira → geração → impressão). Cada etapa grava o
avanço na expedição; se uma falhar (ex.: saldo insuficiente), repetir "Comprar etiqueta" continua de onde parou
e nunca coloca uma segunda etiqueta no carrinho.

Regra fiscal (Felipe, 09/12/2026): em produção a etiqueta só sai com a chave da NF-e autorizada da expedição.
No sandbox, ou se o parâmetro de exceção for ligado, sai com declaração de conteúdo.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import Roles, audit, get_setting, raise_alert, require_role
from apps.fiscal.models import FiscalDocument

from . import melhorenvio as me
from . import shipping
from .models import MelhorEnvioConfig, Shipment, TrackingEvent

logger = logging.getLogger(__name__)

PROVIDER = "melhorenvio"
SINGLE_VOLUME_COMPANIES = ("correios", "j&t", "jet", "loggi")
SENDER_FIELDS = ("name", "phone", "email", "postal_code", "address", "number", "district", "city", "state_abbr")
FINAL_PROVIDER_STATUS = ("delivered", "canceled", "cancelled")


# ---------------------------------------------------------------- dados de apoio


def sender_problems(sender: dict) -> list[str]:
    labels = {"name": "nome", "phone": "telefone", "email": "e-mail", "postal_code": "CEP", "address": "endereço",
              "number": "número", "district": "bairro", "city": "cidade", "state_abbr": "UF"}
    missing = [labels[k] for k in SENDER_FIELDS if not str(sender.get(k, "")).strip()]
    if not (str(sender.get("company_document", "")).strip() or str(sender.get("document", "")).strip()):
        missing.append("CNPJ ou CPF")
    return missing


def is_nfe_key(key: str) -> bool:
    """Chave de NF-e: 44 dígitos, modelo 55 nas posições 21-22 (65 é NFC-e, que o Melhor Envio não aceita)."""
    return len(key) == 44 and key[20:22] == "55"


def invoice_key(shipment: Shipment) -> str:
    """Chave da NF-e autorizada mais recente da expedição (como foi digitada, só os números)."""
    doc = (shipment.fiscal_documents.filter(status=FiscalDocument.Status.AUTHORIZED).exclude(access_key="")
           .order_by("-updated_at").first())
    return "".join(ch for ch in doc.access_key if ch.isdigit()) if doc else ""


def fiscal_mode(shipment: Shipment) -> tuple[str, str]:
    """('invoice', chave) | ('declaration', '') | ('blocked', motivo)."""
    key = invoice_key(shipment)
    if key and is_nfe_key(key):
        return "invoice", key
    if settings.MELHOR_ENVIO_ENV != "production" or get_setting("melhorenvio_allow_content_declaration"):
        return "declaration", ""
    if key:
        return "blocked", ("A chave registrada no documento fiscal não é de NF-e (precisa ter 44 dígitos e modelo 55). "
                           "Corrija a chave antes de comprar a etiqueta.")
    return "blocked", ("Registre a NF-e autorizada, com a chave de acesso, no documento fiscal desta expedição "
                       "antes de comprar a etiqueta.")


def _digits(value) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _items(shipment: Shipment) -> list[tuple]:
    prices = {}
    if shipment.order_id:
        prices = {line.sku_id: line.unit_price_cents for line in shipment.order.lines.all()}
    items = []
    for line in shipment.lines.select_related("sku__product"):
        price = prices.get(line.sku_id) or line.sku.price_cents or line.sku.cost_cents or 100
        items.append((line.sku, line.quantity, price))
    return items


def options_for(shipment: Shipment) -> list[shipping.ShippingOption]:
    cep = _digits((shipment.shipping_address or {}).get("cep"))
    if len(cep) != 8:
        raise DomainError("Endereço de entrega sem CEP válido.")
    try:
        return shipping.quote(cep, _items(shipment), use_cache=False)
    except me.MelhorEnvioError as exc:
        raise DomainError(f"Melhor Envio: {exc.message}", status_code=502) from exc


def _recipient(shipment: Shipment) -> dict:
    a = shipment.shipping_address or {}
    user = shipment.user
    return {"name": (a.get("recipient") or user.full_name or user.email)[:100], "phone": _digits(user.phone),
            "email": user.email, "document": _digits(user.cpf), "address": a.get("street", ""),
            "complement": a.get("complement", ""), "number": a.get("number", ""), "district": a.get("district", ""),
            "city": a.get("city", ""), "state_abbr": a.get("state", ""), "country_id": "BR",
            "postal_code": _digits(a.get("cep"))}


def _sender(sender: dict, commercial: bool) -> dict:
    data = {k: str(sender.get(k, "")).strip() for k in SENDER_FIELDS}
    data.update({"complement": str(sender.get("complement", "")).strip(), "country_id": "BR",
                 "postal_code": _digits(sender.get("postal_code")), "phone": _digits(sender.get("phone"))})
    if _digits(sender.get("company_document")):
        data["company_document"] = _digits(sender.get("company_document"))
        data["state_register"] = str(sender.get("state_register", "")).strip() if commercial else "ISENTO"
    else:
        data["document"] = _digits(sender.get("document"))
    return data


def cart_body(shipment: Shipment, option: shipping.ShippingOption, mode: str, key: str) -> dict:
    sender = MelhorEnvioConfig.load().sender or {}
    items = _items(shipment)
    insurance = sum(price * qty for _, qty, price in items)
    packages = option.packages or [{}]
    package = packages[0]
    dims = package.get("dimensions") or package
    volume = {"height": dims.get("height"), "width": dims.get("width"), "length": dims.get("length"),
              "weight": package.get("weight") or dims.get("weight")}
    reference = shipment.order.number if shipment.order_id else (shipment.cycle.code if shipment.cycle_id else shipment.number)
    options = {"insurance_value": me.cents_to_money(insurance), "receipt": False, "own_hand": False,
               "reverse": False, "non_commercial": mode != "invoice", "platform": "PetVila Club",
               "tags": [{"tag": f"{reference} · {shipment.number}", "url": None}]}
    if mode == "invoice":
        options["invoice"] = {"key": key}
    return {
        "service": option.id,
        "from": _sender(sender, mode == "invoice"),
        "to": _recipient(shipment),
        "products": [{"name": sku.display_name[:100], "quantity": qty, "unitary_value": me.cents_to_money(price)}
                     for sku, qty, price in items],
        "volumes": [volume],
        "options": options,
    }


# ---------------------------------------------------------------- compra


def _check_can_buy(shipment: Shipment) -> None:
    from .services import _check_fulfillable

    if shipment.status != Shipment.Status.CHECKED:
        raise DomainError("Confira os itens antes de comprar a etiqueta.")
    _check_fulfillable(shipment)
    if shipment.label_registered_at and shipment.label_provider != PROVIDER:
        raise DomainError("Esta expedição já tem etiqueta registrada à mão.")


def buy_label(shipment: Shipment, *, actor, service_id=None) -> Shipment:
    require_role(actor, Roles.OPERACAO, Roles.GESTOR)
    if not me.is_connected():
        raise DomainError("Conecte a conta do Melhor Envio em Configurações › Integrações.")
    missing = sender_problems(MelhorEnvioConfig.load().sender or {})
    if missing:
        raise DomainError("Complete os dados do remetente em Configurações › Integrações: " + ", ".join(missing) + ".")

    with transaction.atomic():
        shipment = Shipment.objects.select_for_update(of=("self",)).select_related("order", "cycle", "user").get(pk=shipment.pk)
        if shipment.label_registered_at and shipment.label_provider == PROVIDER:
            return shipment
        _check_can_buy(shipment)
        if not shipment.label_external_id:
            mode, key = fiscal_mode(shipment)
            if mode == "blocked":
                raise DomainError(key, code="fiscal_blocked")
            options = options_for(shipment)
            wanted = service_id or shipment.label_service_id
            option = shipping.pick(options, wanted)
            if option is None:
                raise DomainError("O Melhor Envio não tem transportadora disponível para este CEP.")
            if wanted and option.id != int(wanted):
                raise DomainError("O serviço escolhido não está disponível para este envio agora. Escolha outro.")
            if len(option.packages) > 1 and any(c in option.company.lower() for c in SINGLE_VOLUME_COMPANIES):
                raise DomainError(f"{option.label} não aceita mais de um volume na mesma etiqueta. "
                                  "Escolha outra transportadora ou divida o envio.")
            try:
                created = me.get_client().add_to_cart(cart_body(shipment, option, mode, key))
            except me.MelhorEnvioError as exc:
                raise DomainError(f"Melhor Envio recusou a etiqueta: {exc.message}", status_code=502) from exc
            shipment.label_provider = PROVIDER
            shipment.label_external_id = str(created.get("id", ""))
            shipment.label_external_status = str(created.get("status") or "pending")
            shipment.label_service_id = option.id
            shipment.label_cost_cents = me.money_to_cents(created.get("price") or option.full_price_cents / 100)
            shipment.label_commercial = mode == "invoice"
            shipment.carrier = option.company[:80]
            shipment.service = option.name[:80]
            shipment.save()
            audit(actor, "label_cart", shipment, changes={"service": option.label, "id": shipment.label_external_id,
                                                         "cost_cents": shipment.label_cost_cents, "fiscal": mode})
    return _finish_purchase(shipment, actor=actor)


def _finish_purchase(shipment: Shipment, *, actor) -> Shipment:
    client = me.get_client()
    label_id = shipment.label_external_id
    try:
        if shipment.label_external_status in ("", "pending"):
            client.checkout([label_id])
            _set(shipment, label_external_status="released")
        if shipment.label_external_status in ("released", "paid"):
            client.generate([label_id])
            _set(shipment, label_external_status="generated")
        if not shipment.label_print_url:
            _set(shipment, label_print_url=client.print_url([label_id])[:500])
        info = client.order(label_id)
    except me.MelhorEnvioError as exc:
        hint = " Coloque saldo na carteira do Melhor Envio e tente de novo." if "saldo" in exc.message.lower() else ""
        raise DomainError(f"Etiqueta parada no Melhor Envio: {exc.message}.{hint} Repetir continua de onde parou.",
                          status_code=502) from exc
    code = info.get("tracking") or info.get("self_tracking") or info.get("protocol") or label_id
    _set(shipment, tracking_code=str(code)[:80], tracking_url=me.tracking_link(info.get("tracking") or info.get("self_tracking") or ""),
         label_external_status=str(info.get("status") or shipment.label_external_status)[:40],
         label_registered_at=timezone.now())
    audit(actor, "label_registered", shipment, changes={"carrier": shipment.carrier, "tracking": shipment.tracking_code,
                                                        "provider": PROVIDER})
    return shipment


def _set(shipment: Shipment, **fields) -> None:
    for k, v in fields.items():
        setattr(shipment, k, v)
    Shipment.objects.filter(pk=shipment.pk).update(updated_at=timezone.now(), **fields)


# ---------------------------------------------------------------- cancelamento


def _clear_label(shipment: Shipment) -> None:
    _set(shipment, label_provider="", label_external_id="", label_external_status="", label_cost_cents=None,
         label_print_url="", label_commercial=None, tracking_code="", tracking_url="", label_registered_at=None)


def cancel_label(shipment: Shipment, *, actor, reason: str) -> Shipment:
    require_role(actor, Roles.OPERACAO, Roles.GESTOR)
    reason = (reason or "").strip()
    if not reason:
        raise DomainError("Informe o motivo do cancelamento da etiqueta.")
    shipment = Shipment.objects.get(pk=shipment.pk)
    if shipment.label_provider != PROVIDER or not shipment.label_external_id:
        raise DomainError("Esta expedição não tem etiqueta do Melhor Envio.")
    if shipment.status in (Shipment.Status.SHIPPED, Shipment.Status.DELIVERED):
        raise DomainError("O envio já saiu; abra uma ocorrência em vez de cancelar a etiqueta.")
    client = me.get_client()
    old = shipment.label_external_id
    try:
        if shipment.label_external_status in ("", "pending"):
            client.remove_from_cart(old)
        else:
            client.cancel(old, reason)
    except me.MelhorEnvioError as exc:
        raise DomainError(f"Melhor Envio não cancelou a etiqueta: {exc.message}", status_code=502) from exc
    _clear_label(shipment)
    audit(actor, "label_canceled", shipment, reason=reason, changes={"id": old})
    return shipment


# ---------------------------------------------------------------- rastreio


def apply_provider_status(shipment: Shipment, status: str, tracking: str = "") -> str:
    """Aplica a situação da etiqueta informada pelo Melhor Envio. Devolve o que foi feito (para o registro)."""
    from . import services

    status = (status or "").lower()
    updates = {"label_external_status": status[:40]}
    if tracking and tracking != shipment.tracking_code:
        updates.update(tracking_code=tracking[:80], tracking_url=me.tracking_link(tracking))
    _set(shipment, **updates)
    done = "status"
    if status in ("posted", "delivered") and shipment.status == Shipment.Status.CHECKED:
        if get_setting("melhorenvio_auto_ship_on_post"):
            try:
                services.ship(shipment, actor=None, system=True)
                done = "shipped"
            except DomainError as exc:
                raise_alert(OperationalAlert.Kind.LOGISTICS, f"Postagem de {shipment.number} sem baixa no sistema",
                            detail=f"A transportadora registrou a postagem, mas o envio não foi confirmado: {exc.message}",
                            obj=shipment, dedupe_key=f"me-post-blocked:{shipment.pk}")
                return "ship_blocked"
        shipment.refresh_from_db()
    if status == "delivered" and shipment.status in (Shipment.Status.SHIPPED, Shipment.Status.EXCEPTION):
        services.mark_delivered(shipment, actor=None, source="carrier", system=True)
        done = "delivered"
    elif status in ("undelivered", "paused", "suspended"):
        raise_alert(OperationalAlert.Kind.LOGISTICS, f"Entrega de {shipment.number} precisa de atenção",
                    detail=f"Melhor Envio informou: {status}. Veja o rastreio e fale com o cliente.",
                    obj=shipment, dedupe_key=f"me-{status}:{shipment.pk}")
        done = "alert"
    elif status in ("canceled", "cancelled") and shipment.status not in (Shipment.Status.SHIPPED, Shipment.Status.DELIVERED):
        _clear_label(shipment)
        raise_alert(OperationalAlert.Kind.LOGISTICS, f"Etiqueta de {shipment.number} cancelada no Melhor Envio",
                    detail="A etiqueta foi cancelada (vencida ou pelo painel). Compre outra antes de postar.",
                    obj=shipment, dedupe_key=f"me-canceled:{shipment.pk}:{timezone.now():%Y%m%d}")
        done = "label_cleared"
    return done


def sync_label(shipment: Shipment, *, actor=None) -> Shipment:
    if actor is not None:
        require_role(actor, Roles.OPERACAO, Roles.GESTOR, Roles.ATENDIMENTO)
    if shipment.label_provider != PROVIDER or not shipment.label_external_id:
        raise DomainError("Esta expedição não tem etiqueta do Melhor Envio.")
    try:
        info = me.get_client().order(shipment.label_external_id)
    except me.MelhorEnvioError as exc:
        raise DomainError(f"Melhor Envio: {exc.message}", status_code=502) from exc
    apply_provider_status(shipment, str(info.get("status") or ""), str(info.get("tracking") or ""))
    shipment.refresh_from_db()
    return shipment


def handle_webhook(payload: dict) -> TrackingEvent:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    event = TrackingEvent.objects.create(event=str(payload.get("event", ""))[:40], external_id=str(data.get("id", ""))[:80],
                                         status=str(data.get("status", ""))[:40], tracking=str(data.get("tracking") or "")[:80],
                                         payload=payload)
    shipment = Shipment.objects.filter(label_provider=PROVIDER, label_external_id=event.external_id).first() if event.external_id else None
    if shipment is None:
        return event
    event.shipment = shipment
    try:
        status = event.status or event.event.removeprefix("order.")
        apply_provider_status(shipment, status, event.tracking)
    except Exception as exc:  # o aviso fica registrado para reprocessar; nunca devolvemos erro ao provedor
        logger.exception("Falha ao aplicar aviso do Melhor Envio")
        event.error = str(exc)[:255]
    event.save(update_fields=["shipment", "error"])
    return event


def sync_open_labels(limit: int = 100) -> dict:
    """Rotina diária: consulta etiquetas em aberto caso algum aviso do webhook tenha se perdido."""
    result = {"checked": 0, "failed": 0}
    if not me.is_connected():
        return result
    qs = (Shipment.objects.filter(label_provider=PROVIDER).exclude(label_external_id="")
          .exclude(label_external_status__in=FINAL_PROVIDER_STATUS)
          .exclude(status__in=[Shipment.Status.DELIVERED, Shipment.Status.CANCELED]).order_by("updated_at")[:limit])
    for shipment in qs:
        try:
            sync_label(shipment)
            result["checked"] += 1
        except DomainError:
            result["failed"] += 1
    return result
