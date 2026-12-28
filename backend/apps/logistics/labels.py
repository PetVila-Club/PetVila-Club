"""Etiqueta pelo Melhor Envio: comprar, imprimir, cancelar e acompanhar o rastreio de uma expedição.

Compra em etapas (carrinho → pagamento com o saldo da carteira → geração → impressão). Cada etapa grava o
avanço na etiqueta; se uma falhar (ex.: saldo insuficiente), repetir "Comprar etiqueta" continua de onde parou
e nunca coloca uma segunda etiqueta no carrinho para o mesmo volume.

Cada volume tem a sua etiqueta (ShipmentLabel), que nunca é apagada: cancelada, fica no histórico com o reembolso.
Os campos label_* da expedição são só o resumo das etiquetas ativas (refresh_summary). Na loja avulsa a etiqueta usa
os volumes confirmados na Conferência de expedição (conference.py); box do Club e ração seguem como antes.

Regra fiscal (Felipe, 09/12/2026): em produção a etiqueta só sai com a chave da NF-e autorizada da expedição.
No sandbox, ou se o parâmetro de exceção for ligado, sai com declaração de conteúdo.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.exceptions import ConflictError, DomainError
from apps.core.models import OperationalAlert
from apps.core.services import Roles, audit, get_setting, raise_alert, require_role
from apps.fiscal.models import FiscalDocument

from . import melhorenvio as me
from . import shipping
from .models import LabelPrintJob, MelhorEnvioConfig, Shipment, ShipmentLabel, TrackingEvent

logger = logging.getLogger(__name__)

PROVIDER = "melhorenvio"
SINGLE_VOLUME_COMPANIES = ("correios", "j&t", "jet", "loggi")
SENDER_FIELDS = ("name", "phone", "email", "postal_code", "address", "number", "district", "city", "state_abbr")
FINAL_PROVIDER_STATUS = ("delivered", "canceled", "cancelled")
CANCELED_STATUS = ("canceled", "cancelled")
IN_TRANSIT_STATUS = ("posted", "delivered", "undelivered", "paused", "suspended")
# Do menos para o mais adiantado: com vários volumes, a expedição mostra a situação do mais atrasado.
STATUS_ORDER = ("", "pending", "released", "paid", "generated", "received", "posted", "delivered")
# Uma operação de etiqueta por vez em cada expedição. Maior que o tempo limite do servidor (60 s): se o processo
# morrer no meio, a trava se solta sozinha.
BUSY_FOR = timedelta(seconds=90)
PRICE_TOLERANCE_CENTS = 100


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


def unit_prices(shipment: Shipment) -> dict[int, int]:
    return {sku.pk: price for sku, _, price in _items(shipment)}


def box_plan(shipment: Shipment):
    """Box do Club desta expedição (kit do ciclo ou reenvio dele); None para loja avulsa e ração."""
    if shipment.cycle_id and shipment.cycle.plan_id:
        return shipment.cycle.plan
    return None


def _brl(cents: int) -> str:
    return f"R$ {cents / 100:.2f}".replace(".", ",")


def needs_conference(shipment: Shipment) -> bool:
    """Pedido da loja (e reenvio dele): a etiqueta só sai com a embalagem conferida."""
    return bool(shipment.order_id)


def active_labels(shipment: Shipment) -> list[ShipmentLabel]:
    return list(shipment.labels.filter(canceled_at__isnull=True).order_by("volume_position"))


@contextmanager
def exclusive(shipment: Shipment):
    """Trava a expedição durante uma operação no Melhor Envio, sem segurar transação enquanto a API responde."""
    now = timezone.now()
    taken = Shipment.objects.filter(pk=shipment.pk).filter(
        Q(label_busy_until__isnull=True) | Q(label_busy_until__lt=now)).update(label_busy_until=now + BUSY_FOR)
    if not taken:
        raise ConflictError("Já há uma operação de etiqueta em andamento nesta expedição. Aguarde e atualize a tela.",
                            code="label_busy")
    try:
        yield
    finally:
        Shipment.objects.filter(pk=shipment.pk).update(label_busy_until=None)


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
        if needs_conference(shipment):
            from .conference import current_volumes

            return shipping.quote_volumes(cep, current_volumes(shipment), unit_prices(shipment), use_cache=False)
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


@dataclass
class Parcel:
    """O que vai numa etiqueta: o volume (kg e cm, como a API pede) e os produtos dentro dele."""

    position: int
    volume: dict
    items: list[tuple]


def parcels(shipment: Shipment, option: shipping.ShippingOption) -> list[Parcel]:
    items = _items(shipment)
    if not needs_conference(shipment):
        return [Parcel(1, _box_volume(shipment, items) or _volume((option.packages or [{}])[0]), items)]
    from .conference import confirmed_volumes

    by_id = {sku.pk: (sku, price) for sku, _, price in items}
    return [Parcel(v["position"],
                   {"height": float(v["height_cm"]), "width": float(v["width_cm"]), "length": float(v["length_cm"]),
                    "weight": round(v["gross_weight_g"] / 1000, 3)},
                   [(by_id[i["sku_id"]][0], i["quantity"], by_id[i["sku_id"]][1]) for i in v["items"]])
            for v in confirmed_volumes(shipment)]


def cart_body(shipment: Shipment, option: shipping.ShippingOption, parcel: Parcel, mode: str, key: str,
              agency: int | None = None) -> dict:
    sender = MelhorEnvioConfig.load().sender or {}
    items = parcel.items
    insurance = sum(price * qty for _, qty, price in items)
    reference = shipment.order.number if shipment.order_id else (shipment.cycle.code if shipment.cycle_id else shipment.number)
    tag = f"{reference} · {shipment.number}" + (f" · volume {parcel.position}" if parcel.position > 1 else "")
    options = {"insurance_value": me.cents_to_money(insurance), "receipt": False, "own_hand": False,
               "reverse": False, "non_commercial": mode != "invoice", "platform": "PetVila Club",
               "reminder": tag[:100], "tags": [{"tag": tag, "url": None}]}
    if mode == "invoice":
        options["invoice"] = {"key": key}
    body = {
        "service": option.id,
        "from": _sender(sender, mode == "invoice"),
        "to": _recipient(shipment),
        "products": [{"name": sku.display_name[:100], "quantity": str(qty),
                      "unitary_value": f"{me.cents_to_money(price):.2f}"}
                     for sku, qty, price in items],
        "volumes": [parcel.volume],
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
    # Compra pela metade segue com os volumes que já foram para o carrinho.
    if needs_conference(shipment) and not shipment.packing_confirmed_at and not active_labels(shipment):
        raise DomainError("Confirme a embalagem, o peso e as medidas na Conferência de expedição antes de comprar a "
                          "etiqueta.", code="packing_required")


def _add_to_cart(shipment, option, parcel, mode, key, agency, sender) -> dict:
    client = me.get_client()
    try:
        return client.add_to_cart(cart_body(shipment, option, parcel, mode, key, agency))
    except me.MelhorEnvioError as exc:
        first = exc
    retry_agency = None
    if not agency and any(c in option.company.lower() for c in AGENCY_RETRY_COMPANIES):
        retry_agency = find_agency(option, sender)
    if retry_agency:
        try:
            return client.add_to_cart(cart_body(shipment, option, parcel, mode, key, retry_agency))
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


def buy_label(shipment: Shipment, *, actor, service_id=None, system: bool = False,
              expected_cents: int | None = None) -> Shipment:
    """system=True: compra feita pela loja sozinha (NF-e autorizada com a compra automática ligada).

    expected_cents: frete que o operador viu na tela. Se a cotação subiu desde então, devolve 409 sem comprar.
    """
    try:
        if not system:
            require_role(actor, Roles.OPERACAO, Roles.GESTOR)
        with exclusive(shipment):
            return _buy_label(shipment, actor=actor, service_id=service_id, system=system, expected_cents=expected_cents)
    except DomainError as exc:
        alert = getattr(exc, "me_alert", None)
        if alert:
            raise_alert(OperationalAlert.Kind.INTEGRATION, alert["title"], detail=alert["detail"], obj=shipment,
                        dedupe_key=alert["dedupe_key"])
        raise


def _buy_label(shipment: Shipment, *, actor, service_id, system: bool, expected_cents: int | None) -> Shipment:
    if not me.is_connected():
        raise DomainError("Conecte a conta do Melhor Envio em Configurações › Integrações.")
    missing = sender_problems(MelhorEnvioConfig.load().sender or {})
    if missing:
        raise DomainError("Complete os dados do remetente em Configurações › Integrações: " + ", ".join(missing) + ".")
    shipment = Shipment.objects.select_related("order", "cycle", "user", "resend_of").get(pk=shipment.pk)
    if shipment.label_registered_at and shipment.label_provider == PROVIDER:
        return shipment
    _check_can_buy(shipment)
    existing = active_labels(shipment)
    if any(label.cancel_requested_at for label in existing):
        raise DomainError("Há um cancelamento de etiqueta sem confirmação do Melhor Envio. Atualize o rastreio e tente "
                          "de novo.", code="cancel_pending")
    expected = shipment.volumes.count() if needs_conference(shipment) else 1
    if len(existing) < expected:
        _fill_cart(shipment, existing, actor=actor, service_id=service_id, system=system, expected_cents=expected_cents)
    return _finish_purchase(shipment, actor=actor)


def _fill_cart(shipment: Shipment, existing: list[ShipmentLabel], *, actor, service_id, system: bool,
               expected_cents: int | None) -> None:
    """Põe no carrinho a etiqueta de cada volume que ainda não tem uma."""
    mode, key = fiscal_mode(shipment)
    if mode == "blocked":
        raise DomainError(key, code="fiscal_blocked")
    options = options_for(shipment)
    # Retomada: os volumes que faltam seguem no serviço dos que já estão no carrinho.
    wanted = existing[0].service_id if existing else service_id or default_service_id(shipment, options)
    option = shipping.pick(options, wanted)
    if option is None:
        raise DomainError("O Melhor Envio não tem transportadora disponível para este CEP.")
    if wanted and option.id != int(wanted):
        raise DomainError("O serviço escolhido não está disponível para este envio agora. Escolha outro.")
    if not existing:
        limit = shipment.packing_quote_cents + PRICE_TOLERANCE_CENTS if system and shipment.packing_quote_cents else expected_cents
        if limit is not None and option.full_price_cents > limit:
            raise ConflictError(f"O frete de {option.label} mudou para {_brl(option.full_price_cents)}. "
                                "Confira o novo valor antes de comprar.", code="freight_changed",
                                data={"price_cents": option.full_price_cents})
    if (not needs_conference(shipment) and len(option.packages) > 1
            and any(c in option.company.lower() for c in SINGLE_VOLUME_COMPANIES)):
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
    done = {label.volume_position for label in existing}
    todo = [p for p in parcels(shipment, option) if p.position not in done]
    for parcel in todo:
        created = _add_to_cart(shipment, option, parcel, mode, key, agency, sender)
        label = ShipmentLabel.objects.create(
            shipment=shipment, volume_position=parcel.position, package=parcel.volume,
            external_id=str(created.get("id", "")), external_status=str(created.get("status") or "pending")[:40],
            service_id=option.id, carrier=option.company[:80], service=option.name[:80],
            cost_cents=me.money_to_cents(created.get("price") or option.full_price_cents / 100 / max(1, len(todo))),
            commercial=mode == "invoice", created_by=actor if getattr(actor, "is_authenticated", False) else None)
        refresh_summary(shipment)
        audit(actor, "label_cart", shipment, changes={"service": option.label, "id": label.external_id, "fiscal": mode,
                                                     "cost_cents": label.cost_cents, "volume": parcel.position})


def _provider_stage(info: dict) -> str:
    """Situação de uma etiqueta pela consulta do pedido no Melhor Envio."""
    status = str(info.get("status") or "").lower()
    if status in CANCELED_STATUS or info.get("canceled_at"):
        return "canceled"
    if status in ("", "pending", "released", "paid"):
        if info.get("generated_at"):
            return "generated"
        return "released" if info.get("paid_at") or status in ("released", "paid") else "pending"
    return status


def _finish_purchase(shipment: Shipment, *, actor) -> Shipment:
    client = me.get_client()
    labels = active_labels(shipment)
    try:
        for label in labels:
            if label.checkout_uncertain:  # o pagamento ficou sem resposta: pergunta antes de pagar de novo
                stage = _provider_stage(client.order(label.external_id))
                _set_label(label, checkout_uncertain=False, external_status=stage,
                           paid_at=label.paid_at or (timezone.now() if stage not in ("pending", "canceled") else None))
                if stage == "canceled":
                    _mark_canceled(label, reason="Cancelada no Melhor Envio")
                    raise DomainError("A etiqueta foi cancelada no Melhor Envio. Compre outra.")
        to_pay = [label for label in labels if label.external_status in ("", "pending")]
        if to_pay:
            for label in to_pay:
                _set_label(label, checkout_uncertain=True)
            try:
                client.checkout([label.external_id for label in to_pay])
            except me.MelhorEnvioError as exc:
                if exc.status is not None and exc.status < 500:  # recusa clara (ex.: saldo): nada foi pago
                    for label in to_pay:
                        _set_label(label, checkout_uncertain=False)
                raise
            for label in to_pay:
                _set_label(label, external_status="released", paid_at=timezone.now(), checkout_uncertain=False)
        to_generate = [label for label in labels if label.external_status in ("released", "paid")]
        if to_generate:
            client.generate([label.external_id for label in to_generate])
            for label in to_generate:
                _set_label(label, external_status="generated")
        for label in labels:
            if not label.print_url:
                _set_label(label, print_url=client.print_url([label.external_id])[:500])
            info = client.order(label.external_id)
            tracking = str(info.get("tracking") or info.get("self_tracking") or "")
            _set_label(label, tracking_code=str(tracking or info.get("protocol") or label.external_id)[:80],
                       tracking_url=me.tracking_link(tracking), issued_at=label.issued_at or timezone.now(),
                       external_status=str(info.get("status") or label.external_status)[:40])
    except me.MelhorEnvioError as exc:
        hint = " Coloque saldo na carteira do Melhor Envio e tente de novo." if "saldo" in exc.message.lower() else ""
        raise DomainError(f"Etiqueta parada no Melhor Envio: {exc.message}.{hint} Repetir continua de onde parou.",
                          status_code=502) from exc
    finally:
        refresh_summary(shipment)
    audit(actor, "label_registered", shipment, changes={
        "carrier": shipment.carrier, "tracking": [label.tracking_code for label in labels], "provider": PROVIDER})
    from .printing import after_label_registered

    shipment_id = shipment.pk
    transaction.on_commit(lambda: after_label_registered(shipment_id))
    return shipment


def _set(shipment: Shipment, **fields) -> None:
    for k, v in fields.items():
        setattr(shipment, k, v)
    Shipment.objects.filter(pk=shipment.pk).update(updated_at=timezone.now(), **fields)


def _set_label(label: ShipmentLabel, **fields) -> None:
    for k, v in fields.items():
        setattr(label, k, v)
    ShipmentLabel.objects.filter(pk=label.pk).update(updated_at=timezone.now(), **fields)


def refresh_summary(shipment: Shipment) -> None:
    """Resumo das etiquetas ativas na expedição, usado nos quadros, no financeiro e na Minha Vila."""
    labels = active_labels(shipment)
    if not labels:
        _set(shipment, label_provider="", label_external_id="", label_external_status="", label_cost_cents=None,
             label_print_url="", label_commercial=None, tracking_code="", tracking_url="", label_registered_at=None)
        return
    first = labels[0]
    odd = [label.external_status for label in labels if label.external_status not in STATUS_ORDER]
    status = odd[0] if odd else min((label.external_status for label in labels), key=STATUS_ORDER.index)
    expected = shipment.volumes.count() if needs_conference(shipment) else 1
    complete = len(labels) >= expected and all(label.issued_at for label in labels)
    _set(shipment, label_provider=PROVIDER, label_external_id=first.external_id, label_external_status=status,
         label_service_id=first.service_id, label_cost_cents=sum(label.total_cents for label in labels),
         label_print_url=first.print_url, label_commercial=first.commercial, carrier=first.carrier, service=first.service,
         tracking_code=first.tracking_code if complete else "", tracking_url=first.tracking_url if complete else "",
         label_registered_at=max(label.issued_at for label in labels) if complete else None)


# ---------------------------------------------------------------- cancelamento


def _mark_canceled(label: ShipmentLabel, *, reason: str = "") -> None:
    """Cancelamento confirmado pelo Melhor Envio. O que foi pago vira reembolso pendente na carteira."""
    if label.canceled_at:
        return
    paid = bool(label.paid_at or label.issued_at)
    _set_label(label, external_status="canceled", canceled_at=timezone.now(),
               cancel_reason=(label.cancel_reason or reason)[:255],
               refund_status=ShipmentLabel.Refund.PENDING if paid else ShipmentLabel.Refund.NONE,
               refund_cents=label.total_cents if paid else 0)
    LabelPrintJob.objects.filter(label=label, status__in=("pending", "printing", "failed")).update(
        status=LabelPrintJob.Status.CANCELED, updated_at=timezone.now())


def _after_cancel(shipment: Shipment) -> None:
    refresh_summary(shipment)
    if not active_labels(shipment) and shipment.packing_confirmed_at:
        # Nova preparação: os volumes ficam preenchidos, mas o operador confere e confirma de novo.
        _set(shipment, packing_confirmed_at=None, packing_confirmed_by=None, packing_quote_cents=None)


def cancel_label(shipment: Shipment, *, actor, reason: str) -> Shipment:
    """Cancela as etiquetas ativas da expedição. Não mexe no pedido, no pagamento, na nota nem no estoque."""
    require_role(actor, Roles.OPERACAO, Roles.GESTOR)
    reason = (reason or "").strip()
    if not reason:
        raise DomainError("Informe o motivo do cancelamento da etiqueta.")
    with exclusive(shipment):
        shipment = Shipment.objects.get(pk=shipment.pk)
        labels = active_labels(shipment)
        if not labels:
            raise DomainError("Esta expedição não tem etiqueta do Melhor Envio.")
        if shipment.status in (Shipment.Status.SHIPPED, Shipment.Status.DELIVERED):
            raise DomainError("O envio já saiu; abra uma ocorrência em vez de cancelar a etiqueta.")
        try:
            for label in labels:
                _cancel_one(label, actor=actor, reason=reason)
        except me.MelhorEnvioError as exc:
            raise DomainError(f"Melhor Envio não cancelou a etiqueta: {exc.message}", status_code=502) from exc
        finally:
            _after_cancel(shipment)
    waiting = [label.external_id for label in active_labels(shipment)]
    audit(actor, "label_cancel_requested" if waiting else "label_canceled", shipment, reason=reason,
          changes={"id": [label.external_id for label in labels], "waiting": waiting})
    return shipment


def _cancel_one(label: ShipmentLabel, *, actor, reason: str) -> None:
    client = me.get_client()
    who = actor if getattr(actor, "is_authenticated", False) else None
    if label.external_status in ("", "pending") and not label.checkout_uncertain:
        try:
            client.remove_from_cart(label.external_id)
        except me.MelhorEnvioError as exc:
            if exc.status != 404:  # já não está no carrinho: nada a pagar
                raise
        _set_label(label, cancel_reason=reason[:255], canceled_by=who)
        _mark_canceled(label)
        return
    # A situação de verdade é a do Melhor Envio: pode ter sido postada ou cancelada por lá.
    stage = _provider_stage(client.order(label.external_id))
    if stage in IN_TRANSIT_STATUS:
        _set_label(label, external_status=stage)
        raise DomainError("A transportadora já recebeu este pacote, então a etiqueta não pode mais ser cancelada. "
                          "Abra uma ocorrência.")
    _set_label(label, cancel_reason=reason[:255], canceled_by=who, cancel_requested_at=timezone.now(),
               checkout_uncertain=False,
               paid_at=label.paid_at or (timezone.now() if stage not in ("pending", "canceled") else None))
    if stage == "canceled":
        _mark_canceled(label)
        return
    if stage == "pending":  # pagamento que não chegou a acontecer
        client.remove_from_cart(label.external_id)
        _mark_canceled(label)
        return
    try:
        answer = client.cancel(label.external_id, reason)
    except me.MelhorEnvioError as exc:
        if exc.status is not None and exc.status < 500:  # recusa clara; sem resposta, o pedido fica em aberto
            _set_label(label, cancel_requested_at=None, cancel_reason="", canceled_by=None)
        raise
    row = answer.get(label.external_id) if isinstance(answer, dict) else None
    if not (isinstance(row, dict) and row.get("canceled") is True):
        if _provider_stage(client.order(label.external_id)) != "canceled":
            return  # aceito, mas sem confirmação: espera o aviso do Melhor Envio
    _mark_canceled(label)


def resolve_refund(label: ShipmentLabel, *, actor, confirmed: bool, cents: int | None = None) -> ShipmentLabel:
    """O Melhor Envio não avisa o estorno pela API: o financeiro confere o extrato da carteira e registra aqui."""
    require_role(actor, Roles.GESTOR, Roles.FINANCEIRO)
    with transaction.atomic():
        label = ShipmentLabel.objects.select_for_update().get(pk=label.pk)
        if label.refund_status == ShipmentLabel.Refund.NONE:
            raise DomainError("Esta etiqueta não tem reembolso a conferir.")
        value = 0 if not confirmed else label.total_cents if cents is None else int(cents)
        if not 0 <= value <= label.total_cents:
            raise DomainError("O reembolso não pode passar do valor pago pela etiqueta.")
        _set_label(label, refund_status=ShipmentLabel.Refund.CONFIRMED if confirmed else ShipmentLabel.Refund.DENIED,
                   refund_cents=value, refund_at=timezone.now(), refund_by=actor)
    audit(actor, "label_refund_confirmed" if confirmed else "label_refund_denied", label.shipment,
          changes={"id": label.external_id, "cents": value})
    return label


def adjust_cost(label: ShipmentLabel, *, actor, cents: int, note: str) -> ShipmentLabel:
    """Cobrança ou crédito posterior da transportadora (ex.: peso conferido no posto)."""
    require_role(actor, Roles.GESTOR, Roles.FINANCEIRO)
    note = (note or "").strip()
    if not note:
        raise DomainError("Informe o motivo do ajuste.")
    if label.cost_cents + cents < 0:
        raise DomainError("O crédito não pode passar do custo da etiqueta.")
    _set_label(label, adjustment_cents=cents, adjustment_note=note[:255])
    if label.canceled_at is None:
        refresh_summary(label.shipment)
    audit(actor, "label_adjusted", label.shipment, reason=note, changes={"id": label.external_id, "cents": cents})
    return label


# ---------------------------------------------------------------- rastreio


def apply_provider_status(label: ShipmentLabel, status: str, tracking: str = "") -> str:
    """Aplica a situação da etiqueta informada pelo Melhor Envio. Devolve o que foi feito (para o registro)."""
    from . import services

    if label.canceled_at:
        return "ignored"  # aviso atrasado de etiqueta que já saiu do pedido
    shipment = label.shipment
    status = (status or "").lower()
    updates = {"external_status": status[:40]}
    if tracking and tracking != label.tracking_code:
        updates.update(tracking_code=tracking[:80], tracking_url=me.tracking_link(tracking))
    if status in CANCELED_STATUS:
        asked = label.cancel_requested_at is not None
        _mark_canceled(label, reason="Cancelada no Melhor Envio (vencida ou pelo painel deles)")
        if shipment.status in (Shipment.Status.SHIPPED, Shipment.Status.DELIVERED):
            return "status"
        _after_cancel(shipment)
        if not asked:
            raise_alert(OperationalAlert.Kind.LOGISTICS, f"Etiqueta de {shipment.number} cancelada no Melhor Envio",
                        detail="A etiqueta foi cancelada (vencida ou pelo painel). Compre outra antes de postar.",
                        obj=shipment, dedupe_key=f"me-canceled:{shipment.pk}:{timezone.now():%Y%m%d}")
        return "label_cleared"
    _set_label(label, **updates)
    refresh_summary(shipment)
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
        if all(other.external_status == "delivered" for other in active_labels(shipment)):
            services.mark_delivered(shipment, actor=None, source="carrier", system=True)
            done = "delivered"
    elif status in ("undelivered", "paused", "suspended"):
        raise_alert(OperationalAlert.Kind.LOGISTICS, f"Entrega de {shipment.number} precisa de atenção",
                    detail=f"Melhor Envio informou: {status}. Veja o rastreio e fale com o cliente.",
                    obj=shipment, dedupe_key=f"me-{status}:{label.pk}")
        done = "alert"
    return done


def _sync(label: ShipmentLabel) -> None:
    try:
        info = me.get_client().order(label.external_id)
    except me.MelhorEnvioError as exc:
        raise DomainError(f"Melhor Envio: {exc.message}", status_code=502) from exc
    status = "canceled" if info.get("canceled_at") else str(info.get("status") or label.external_status)
    apply_provider_status(label, status, str(info.get("tracking") or ""))


def sync_label(shipment: Shipment, *, actor=None) -> Shipment:
    if actor is not None:
        require_role(actor, Roles.OPERACAO, Roles.GESTOR, Roles.ATENDIMENTO)
    labels = active_labels(shipment)
    if not labels:
        raise DomainError("Esta expedição não tem etiqueta do Melhor Envio.")
    for label in labels:
        _sync(label)
    shipment.refresh_from_db()
    return shipment


def handle_webhook(payload: dict) -> TrackingEvent:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    event = TrackingEvent.objects.create(event=str(payload.get("event", ""))[:40], external_id=str(data.get("id", ""))[:80],
                                         status=str(data.get("status", ""))[:40], tracking=str(data.get("tracking") or "")[:80],
                                         payload=payload)
    label = (ShipmentLabel.objects.select_related("shipment").filter(external_id=event.external_id).first()
             if event.external_id else None)
    if label is None:
        return event
    event.shipment = label.shipment
    try:
        status = event.status or event.event.removeprefix("order.")
        apply_provider_status(label, status, event.tracking)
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
    qs = (ShipmentLabel.objects.select_related("shipment").filter(canceled_at__isnull=True)
          .exclude(external_status__in=FINAL_PROVIDER_STATUS)
          .exclude(shipment__status__in=[Shipment.Status.DELIVERED, Shipment.Status.CANCELED]).order_by("updated_at")[:limit])
    for label in qs:
        try:
            _sync(label)
            result["checked"] += 1
        except DomainError:
            result["failed"] += 1
    return result
