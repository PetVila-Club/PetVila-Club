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
           .exclude(provider_environment="homologacao").order_by("-updated_at").first())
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


def box_plan(shipment: Shipment):
    """Box do Club desta expedição (kit do ciclo ou reenvio dele); None para loja avulsa e ração."""
    if shipment.cycle_id and shipment.cycle.plan_id:
        return shipment.cycle.plan
    return None


def package_summary(shipment: Shipment) -> dict | None:
    """Peso do envio do box (caixa vazia + itens) para mostrar na expedição. None se não for box."""
    plan = box_plan(shipment)
    if plan is None:
        return None
    return shipping.box_package(plan, _items(shipment))


def options_for(shipment: Shipment) -> list[shipping.ShippingOption]:
    cep = _digits((shipment.shipping_address or {}).get("cep"))
    if len(cep) != 8:
        raise DomainError("Endereço de entrega sem CEP válido.")
    try:
        return shipping.quote(cep, _items(shipment), use_cache=False, box=box_plan(shipment))
    except me.MelhorEnvioError as exc:
        raise DomainError(f"Melhor Envio: {exc.message}", status_code=502) from exc


def promised_option(shipment: Shipment, options: list[shipping.ShippingOption]) -> shipping.ShippingOption | None:
    """Assinatura com dia de receber: o frete que cumpre o prazo usado na previsão ao cliente.

    A previsão foi feita com o prazo da opção mais barata do dia da assinatura (Subscription.delivery_transit_days).
    Na etiqueta vale a mais barata que chega nesse prazo; se nenhuma chega, a mais rápida. Sem previsão, None.
    """
    cycle = shipment.cycle if shipment.cycle_id else None
    promised = getattr(getattr(cycle, "subscription", None), "delivery_transit_days", None)
    if not promised or not getattr(cycle.subscription, "delivery_day", None) or not options:
        return None
    timed = [o for o in options if o.eta_days]
    fitting = [o for o in timed if o.eta_days <= promised]
    if fitting:
        return fitting[0]  # options já vêm da mais barata para a mais cara
    return min(timed, key=lambda o: (o.eta_days, o.price_cents)) if timed else None


def default_service_id(shipment: Shipment, options: list[shipping.ShippingOption]) -> int | None:
    """Serviço que a etiqueta usa quando ninguém escolheu outro."""
    if shipment.label_service_id:
        return shipment.label_service_id
    promised = promised_option(shipment, options)
    return promised.id if promised else None


def _recipient(shipment: Shipment) -> dict:
    a = shipment.shipping_address or {}
    user = shipment.user
    return {"name": (a.get("recipient") or user.full_name or user.email)[:100], "phone": _digits(user.phone),
            "email": user.email, "document": _digits(user.cpf), "state_register": "ISENTO",
            "address": str(a.get("street", "")).strip(), "complement": str(a.get("complement", "")).strip(),
            "number": str(a.get("number", "")).strip() or "S/N", "district": str(a.get("district", "")).strip(),
            "city": str(a.get("city", "")).strip(), "state_abbr": str(a.get("state", "")).strip().upper(),
            "country_id": "BR", "postal_code": _digits(a.get("cep"))}


def recipient_problems(to: dict) -> list[str]:
    labels = {"name": "nome", "postal_code": "CEP", "address": "rua", "district": "bairro", "city": "cidade",
              "state_abbr": "UF"}
    missing = [label for key, label in labels.items() if not to.get(key)]
    if len(to.get("document", "")) != 11:
        missing.append("CPF")
    if len(to.get("phone", "")) < 10:
        missing.append("telefone com DDD")
    return missing


def _sender(sender: dict, commercial: bool) -> dict:
    data = {k: str(sender.get(k, "")).strip() for k in SENDER_FIELDS}
    data.update({"complement": str(sender.get("complement", "")).strip(), "country_id": "BR",
                 "postal_code": _digits(sender.get("postal_code")), "phone": _digits(sender.get("phone")),
                 "state_abbr": str(sender.get("state_abbr", "")).strip().upper()})
    if _digits(sender.get("company_document")):
        data["company_document"] = _digits(sender.get("company_document"))
        # Com NF-e vai a inscrição estadual; com declaração de conteúdo o campo vai vazio (regra do Melhor Envio).
        data["state_register"] = str(sender.get("state_register", "")).strip() if commercial else ""
        if _digits(sender.get("economic_activity_code")):
            data["economic_activity_code"] = _digits(sender.get("economic_activity_code"))
    else:
        data["document"] = _digits(sender.get("document"))
    return data


def _number(value, default: float) -> float:
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _volume(package: dict) -> dict:
    dims = package.get("dimensions") if isinstance(package.get("dimensions"), dict) else package
    length, width, height = me.FALLBACK_DIMENSIONS_CM
    return {
        "height": _number(dims.get("height"), height),
        "width": _number(dims.get("width"), width),
        "length": _number(dims.get("length"), length),
        "weight": _number(package.get("weight") or dims.get("weight"), me.FALLBACK_WEIGHT_G / 1000),
    }


def _box_volume(shipment: Shipment, items: list[tuple]) -> dict | None:
    """Box do Club: o volume é a caixa, com o peso da caixa vazia + itens (não o que a cotação devolveu)."""
    plan = box_plan(shipment)
    if plan is None:
        return None
    pkg = shipping.box_package(plan, items)
    return {"height": pkg["height_cm"], "width": pkg["width_cm"], "length": pkg["length_cm"],
            "weight": round(pkg["total_weight_g"] / 1000, 3)}


# Envio com declaração de conteúdo (DC-e) recusado por transportadora em certos estados/cidades
# (tabela da documentação do Melhor Envio, "Inserir fretes no carrinho").
DCE_RESTRICTIONS = {
    "j&t": ({"CE", "RN"}, {"CE", "RN"}, {"foz do iguacu/PR", "campo grande/MS"}),
    "jet": ({"CE", "RN"}, {"CE", "RN"}, {"foz do iguacu/PR", "campo grande/MS"}),
    "loggi": ({"CE", "RN"}, {"CE", "RN"}, set()),
    "total express": ({"CE", "RN"}, {"CE", "RN"}, {"foz do iguacu/PR", "cascavel/PR"}),
    "jadlog": ({"CE", "RN", "PR"}, {"CE", "RN"}, set()),
    "azul": ({"CE", "RN"}, {"CE", "RN"}, set()),
    "latam": ({"CE", "RN"}, {"CE", "RN"}, {"foz do iguacu/PR", "goiania/GO", "natal/RN", "brasilia/DF"}),
    "buslog": ({"CE", "RN"}, {"CE", "RN"}, set()),
    "imile": ({"CE", "RN"}, {"CE", "RN"}, set()),
}
# Transportadoras que pedem a agência de postagem no carrinho.
AGENCY_COMPANIES = ("latam", "azul", "buslog")
# Jadlog: a documentação diz que não precisa, mas o sandbox recusa sem agência; tentamos com agência se recusar.
AGENCY_RETRY_COMPANIES = ("jadlog",)


def _plain(text: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", str(text or "")) if unicodedata.category(c) != "Mn").lower().strip()


def dce_blocked(company: str, origin: dict, destination: dict) -> bool:
    name = company.lower()
    for carrier, (from_states, to_states, from_cities) in DCE_RESTRICTIONS.items():
        if carrier in name:
            city = f"{_plain(origin.get('city'))}/{origin.get('state_abbr', '')}"
            return (origin.get("state_abbr") in from_states or destination.get("state_abbr") in to_states
                    or city in from_cities)
    return False


def find_agency(option: shipping.ShippingOption, sender: dict) -> int | None:
    if not option.company_id:
        return None
    state = str(sender.get("state_abbr", "")).strip().upper()
    city = str(sender.get("city", "")).strip()
    client = me.get_client()
    for kwargs in ({"state": state, "city": city}, {"state": state, "city": ""}):
        try:
            agencies = client.agencies(option.company_id, **kwargs)
        except me.MelhorEnvioError as exc:
            logger.warning("Melhor Envio: agências de %s indisponíveis: %s", option.company, exc.message)
            return None
        if agencies:
            return int(agencies[0]["id"])
    return None


def needs_agency(option: shipping.ShippingOption) -> bool:
    return any(c in option.company.lower() for c in AGENCY_COMPANIES)


def cart_body(shipment: Shipment, option: shipping.ShippingOption, mode: str, key: str,
              agency: int | None = None) -> dict:
    sender = MelhorEnvioConfig.load().sender or {}
    items = _items(shipment)
    insurance = sum(price * qty for _, qty, price in items)
    packages = option.packages or [{}]
    reference = shipment.order.number if shipment.order_id else (shipment.cycle.code if shipment.cycle_id else shipment.number)
    options = {"insurance_value": me.cents_to_money(insurance), "receipt": False, "own_hand": False,
               "reverse": False, "non_commercial": mode != "invoice", "platform": "PetVila Club",
               "reminder": f"{reference} · {shipment.number}"[:100],
               "tags": [{"tag": f"{reference} · {shipment.number}", "url": None}]}
    if mode == "invoice":
        options["invoice"] = {"key": key}
    body = {
        "service": option.id,
        "from": _sender(sender, mode == "invoice"),
        "to": _recipient(shipment),
        "products": [{"name": sku.display_name[:100], "quantity": str(qty),
                      "unitary_value": f"{me.cents_to_money(price):.2f}"}
                     for sku, qty, price in items],
        "volumes": [_box_volume(shipment, items) or _volume(packages[0])],
        "options": options,
    }
    if agency:
        body["agency"] = agency
    return body


# ---------------------------------------------------------------- compra


def _check_can_buy(shipment: Shipment) -> None:
    from .services import _check_fulfillable

    if shipment.status != Shipment.Status.CHECKED:
        raise DomainError("Confira os itens antes de comprar a etiqueta.")
    _check_fulfillable(shipment)
    if shipment.label_registered_at and shipment.label_provider != PROVIDER:
        raise DomainError("Esta expedição já tem etiqueta registrada à mão.")


def _add_to_cart(shipment, option, mode, key, agency, sender) -> dict:
    client = me.get_client()
    try:
        return client.add_to_cart(cart_body(shipment, option, mode, key, agency))
    except me.MelhorEnvioError as exc:
        first = exc
    retry_agency = None
    if not agency and any(c in option.company.lower() for c in AGENCY_RETRY_COMPANIES):
        retry_agency = find_agency(option, sender)
    if retry_agency:
        try:
            return client.add_to_cart(cart_body(shipment, option, mode, key, retry_agency))
        except me.MelhorEnvioError as exc:
            first = exc
    logger.warning("Melhor Envio recusou o carrinho da expedição %s (%s): %s %s", shipment.number, option.label,
                   first.status, str(first.payload)[:2000])
    error = DomainError(f"Melhor Envio recusou a etiqueta ({option.label}): {first.message}", status_code=502)
    # O alerta é gravado fora da transação da compra (que é desfeita com o erro).
    error.me_alert = dict(title=f"Melhor Envio recusou a etiqueta de {shipment.number}",
                          detail=f"{option.label}: {first.message} Resposta completa: {str(first.payload)[:1500]}",
                          dedupe_key=f"me-cart:{shipment.pk}:{timezone.now():%Y%m%d%H%M}")
    raise error from first


def buy_label(shipment: Shipment, *, actor, service_id=None, system: bool = False) -> Shipment:
    """system=True: compra feita pela loja sozinha (NF-e autorizada com a compra automática ligada)."""
    try:
        return _buy_label(shipment, actor=actor, service_id=service_id, system=system)
    except DomainError as exc:
        alert = getattr(exc, "me_alert", None)
        if alert:
            raise_alert(OperationalAlert.Kind.INTEGRATION, alert["title"], detail=alert["detail"], obj=shipment,
                        dedupe_key=alert["dedupe_key"])
        raise


def _buy_label(shipment: Shipment, *, actor, service_id=None, system: bool = False) -> Shipment:
    if not system:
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
            wanted = service_id or default_service_id(shipment, options)
            option = shipping.pick(options, wanted)
            if option is None:
                raise DomainError("O Melhor Envio não tem transportadora disponível para este CEP.")
            if wanted and option.id != int(wanted):
                raise DomainError("O serviço escolhido não está disponível para este envio agora. Escolha outro.")
            if len(option.packages) > 1 and any(c in option.company.lower() for c in SINGLE_VOLUME_COMPANIES):
                raise DomainError(f"{option.label} não aceita mais de um volume na mesma etiqueta. "
                                  "Escolha outra transportadora ou divida o envio.")
            sender = MelhorEnvioConfig.load().sender or {}
            to = _recipient(shipment)
            missing = recipient_problems(to)
            if missing:
                raise DomainError("Faltam dados do cliente para a etiqueta: " + ", ".join(missing)
                                  + ". Corrija o cadastro ou o endereço do pedido.")
            if mode != "invoice" and dce_blocked(option.company, _sender(sender, False), to):
                raise DomainError(f"{option.label} não aceita envio com declaração de conteúdo neste trecho "
                                  "(regra da SEFAZ). Escolha outra transportadora ou envie com NF-e.")
            agency = find_agency(option, sender) if needs_agency(option) else None
            created = _add_to_cart(shipment, option, mode, key, agency, sender)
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
    from .printing import after_label_registered

    shipment_id = shipment.pk
    transaction.on_commit(lambda: after_label_registered(shipment_id))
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
