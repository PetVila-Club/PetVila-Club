"""Conferência de expedição: o operador confirma embalagem, peso, medidas e frete antes de comprar a etiqueta.

A composição do checkout (Shipment.packing_estimate) nunca é alterada; o que foi confirmado fica em ShipmentVolume,
e é só isso que vai para a etiqueta. Vale para pedidos da loja e reenvios deles. Box do Club e ração recorrente
continuam com a embalagem do plano.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import ConflictError, DomainError
from apps.core.services import Roles, audit, require_role

from . import labels, packing, shipping
from . import melhorenvio as me
from .models import Shipment, ShipmentLabel, ShipmentVolume, ShippingPackage

MAX_SIDE_CM = 200
MAX_WEIGHT_G = 100_000
# A partir daqui a diferença precisa de um "ciente" do operador.
WEIGHT_CHANGE_G = 100
WEIGHT_CHANGE_RATIO = 0.10
SIZE_CHANGE_CM = 1
FREIGHT_CHANGE_CENTS = 100

SNAPSHOT = ("kind", "package_id", "package_code", "package_name", "items", "products_weight_g", "package_weight_g",
            "protection_weight_g", "gross_weight_g", "length_cm", "width_cm", "height_cm", "package_cost_cents",
            "protection_cost_cents")


# ---------------------------------------------------------------- composição estimada, sugerida e confirmada


def confirmed_volumes(shipment: Shipment) -> list[dict]:
    """Volumes da conferência, no mesmo formato do motor. Depois de cancelar a etiqueta seguem como preenchimento."""
    return [{**{f: getattr(v, f) for f in SNAPSHOT}, "position": v.position, "length_cm": float(v.length_cm),
             "width_cm": float(v.width_cm), "height_cm": float(v.height_cm)}
            for v in shipment.volumes.order_by("position")]


def suggestion(shipment: Shipment) -> dict:
    """O que o motor recomenda agora, com o cadastro atual de produtos e embalagens."""
    items = [(line.sku, line.quantity) for line in shipment.lines.select_related("sku__product")]
    if not items:
        raise DomainError("Esta expedição não tem produtos.")
    return packing.compositions(items)[0].as_dict()


def current_volumes(shipment: Shipment) -> list[dict]:
    """O melhor dado disponível: o confirmado, o estimado na compra ou a sugestão do motor."""
    return confirmed_volumes(shipment) or (shipment.packing_estimate or {}).get("volumes") or suggestion(shipment)["volumes"]


def _editable(shipment: Shipment) -> None:
    if not labels.needs_conference(shipment):
        raise DomainError("A Conferência de expedição vale para pedidos da loja. O box usa a caixa cadastrada no plano.")
    if shipment.status not in ("pending", "picking", "divergent", "checked"):
        raise DomainError("Este envio já saiu ou foi cancelado.")
    if shipment.order.status in ("pending_payment", "canceled", "refunded"):
        raise DomainError("Pedido sem pagamento confirmado, cancelado ou estornado não pode ser expedido.")
    if shipment.label_registered_at or labels.active_labels(shipment):
        raise DomainError("Cancele a etiqueta atual antes de mudar a embalagem.", code="label_active")


# ---------------------------------------------------------------- validação


def _positive_int(value, what: str, limit: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise DomainError(f"Informe {what}.") from None
    if not 0 < number <= limit:
        raise DomainError(f"Informe {what} entre 1 e {limit}.")
    return number


def _side(value, what: str) -> float:
    try:
        number = Decimal(str(value).replace(",", ".")).quantize(Decimal("0.1"))
    except InvalidOperation:
        raise DomainError(f"Informe {what} em centímetros.") from None
    if not 0 < number <= MAX_SIDE_CM:
        raise DomainError(f"Informe {what} entre 0,1 e {MAX_SIDE_CM} cm.")
    return float(number)


def normalize(shipment: Shipment, raw: list[dict]) -> tuple[list[dict], list[str]]:
    """Valida os volumes enviados pela tela. Devolve (volumes, avisos); dado inválido ou faltando levanta erro."""
    if not isinstance(raw, list) or not raw or not all(isinstance(v, dict) for v in raw):
        raise DomainError("Informe ao menos um volume.")
    if len(raw) > packing.MAX_VOLUMES:
        raise DomainError(f"No máximo {packing.MAX_VOLUMES} volumes por envio.")
    lines = list(shipment.lines.select_related("sku__product"))
    skus = {line.sku_id: line.sku for line in lines}
    expected: dict[int, int] = defaultdict(int)
    for line in lines:
        expected[line.sku_id] += line.quantity
    packages = {p.pk: p for p in ShippingPackage.objects.filter(pk__in=[v["package_id"] for v in raw if v.get("package_id")])}
    placed: dict[int, int] = defaultdict(int)
    volumes, warnings = [], []
    for position, v in enumerate(raw, start=1):
        name = f"do volume {position}"
        kind = v.get("kind") or ("package" if v.get("package_id") else "custom")
        if kind not in ShipmentVolume.Kind.values:
            raise DomainError(f"Tipo de embalagem inválido no volume {position}.")
        package = packages.get(v.get("package_id")) if kind == "package" else None
        if kind == "package" and package is None:
            raise DomainError(f"Escolha a embalagem {name}.")
        if package is not None and not package.is_active:
            raise DomainError(f"A embalagem {package.name} está inativa. Escolha outra.")
        items: dict[int, int] = defaultdict(int)
        for row in v.get("items") or []:
            sku_id = row.get("sku_id") if isinstance(row, dict) else None
            if sku_id not in skus:
                raise DomainError(f"O volume {position} tem um produto que não é desta expedição.")
            quantity = int(row.get("quantity") or 0)
            if quantity < 0:
                raise DomainError(f"Quantidade inválida no volume {position}.")
            if quantity:
                items[sku_id] += quantity
                placed[sku_id] += quantity
        if not items:
            raise DomainError(f"O volume {position} está vazio. Coloque um produto nele ou remova o volume.")
        units = [packing.unit_from_sku(skus[pk]) for pk, quantity in items.items() for _ in range(quantity)]
        products_g = sum((skus[pk].weight_g or 0) * quantity for pk, quantity in items.items())
        no_weight = sorted({skus[pk].display_name for pk in items if not skus[pk].weight_g})
        protected = bool(package) and packing._protected(units, package)
        package_g = package.weight_g if package else int(v.get("package_weight_g") or 0)
        protection_g = package.protection_weight_g if protected else 0
        typed = v.get("gross_weight_g")
        if typed in (None, ""):
            if no_weight or (kind == "custom" and not package_g):
                detail = f": {', '.join(no_weight)} sem peso no cadastro" if no_weight else ""
                raise DomainError(f"Pese o volume {position} fechado e informe o peso{detail}.")
            typed = products_g + package_g + protection_g
        gross = _positive_int(typed, f"o peso {name} (g)", MAX_WEIGHT_G)
        outer = ((package.outer_length_cm, package.outer_width_cm, package.outer_height_cm) if package else (None,) * 3)
        sides = [_side(v.get(field) if v.get(field) not in (None, "") else fallback, f"{label} {name}")
                 for field, label, fallback in zip(("length_cm", "width_cm", "height_cm"),
                                                   ("o comprimento", "a largura", "a altura"), outer)]
        if not no_weight and gross < products_g:
            warnings.append(f"Volume {position}: o peso informado ({gross} g) é menor que o dos produtos ({products_g} g).")
        if package is not None:
            if gross - package_g > package.max_weight_g:
                warnings.append(f"Volume {position}: acima do limite de {package.max_weight_g} g da {package.name}.")
            if not any(u.missing for u in units) and not packing.fits(units, package):
                warnings.append(f"Volume {position}: pelas medidas do cadastro, os produtos não cabem na {package.name}.")
        volumes.append({
            "position": position, "kind": kind, "package_id": package.pk if package else None,
            "package_code": package.code if package else "",
            "package_name": package.name if package else ("Embalagem original do produto" if kind == "own"
                                                          else str(v.get("package_name") or "Outra embalagem")[:80]),
            "items": [{"sku_id": pk, "sku_code": skus[pk].code, "name": skus[pk].display_name, "quantity": quantity}
                      for pk, quantity in items.items()],
            "products_weight_g": products_g, "package_weight_g": package_g, "protection_weight_g": protection_g,
            "gross_weight_g": gross, "length_cm": sides[0], "width_cm": sides[1], "height_cm": sides[2],
            "package_cost_cents": package.cost_cents if package else 0,
            "protection_cost_cents": package.protection_cost_cents if protected else 0,
        })
    for pk, quantity in expected.items():
        if placed[pk] != quantity:
            raise DomainError(f"{skus[pk].display_name}: o pedido tem {quantity} e os volumes somam {placed[pk]}.")
    return volumes, warnings


# ---------------------------------------------------------------- diferenças


def _sides(volume: dict) -> tuple:
    return tuple(sorted(float(volume[f]) for f in ("length_cm", "width_cm", "height_cm")))


def changes(shipment: Shipment, volumes: list[dict], option: shipping.ShippingOption | None) -> list[dict]:
    """O que mudou em relação à compra. relevant=True exige confirmação do operador."""
    before = shipment.packing_estimate or {}
    old = before.get("volumes") or []
    out = []
    if old:
        if len(old) != len(volumes):
            out.append({"field": "volumes", "label": "Volumes", "before": len(old), "after": len(volumes), "relevant": True})
        a, b = sum(v["gross_weight_g"] for v in old), sum(v["gross_weight_g"] for v in volumes)
        if a != b:
            out.append({"field": "weight", "label": "Peso bruto (g)", "before": a, "after": b,
                        "relevant": abs(a - b) >= min(WEIGHT_CHANGE_G, max(1, a * WEIGHT_CHANGE_RATIO))})
        if len(old) == len(volumes):
            pairs = list(zip(sorted(old, key=_sides), sorted(volumes, key=_sides)))
            if any(_sides(x) != _sides(y) for x, y in pairs):
                show = [" + ".join(" × ".join(f"{side:g}" for side in reversed(_sides(v))) for v in row) for row in zip(*pairs)]
                out.append({"field": "size", "label": "Medidas (cm)", "before": show[0], "after": show[1],
                            "relevant": any(abs(p - q) >= SIZE_CHANGE_CM for x, y in pairs for p, q in zip(_sides(x), _sides(y)))})
        names = [", ".join(sorted(v["package_name"] for v in row)) for row in (old, volumes)]
        if names[0] != names[1]:
            out.append({"field": "package", "label": "Embalagem", "before": names[0], "after": names[1], "relevant": False})
    if option is not None:
        if before.get("service_id") and before["service_id"] != option.id:
            out.append({"field": "service", "label": "Transportadora", "before": before.get("service", ""),
                        "after": option.label, "relevant": True})
        quoted = before.get("quoted_cents") if before else None
        if quoted is None and shipment.resend_of_id is None:
            quoted = shipment.order.shipping_quoted_cents or None
        if quoted is not None and quoted != option.full_price_cents:
            out.append({"field": "freight", "label": "Frete (custo)", "before": quoted, "after": option.full_price_cents,
                        "relevant": abs(quoted - option.full_price_cents) >= FREIGHT_CHANGE_CENTS})
    return out


# ---------------------------------------------------------------- cotação e confirmação


def _cep(shipment: Shipment) -> str:
    cep = "".join(ch for ch in str((shipment.shipping_address or {}).get("cep") or "") if ch.isdigit())
    if len(cep) != 8:
        raise DomainError("Endereço de entrega sem CEP válido.")
    return cep


def _options(shipment: Shipment, volumes: list[dict]) -> list[shipping.ShippingOption]:
    if not me.is_connected():
        return []
    try:
        options = shipping.quote_volumes(_cep(shipment), volumes, labels.unit_prices(shipment), use_cache=False)
    except me.MelhorEnvioError as exc:
        raise DomainError(f"Melhor Envio: {exc.message}", status_code=502) from exc
    if not options:
        raise DomainError("Nenhuma transportadora leva estes volumes para este CEP. Revise peso e medidas.")
    return options


def _choose(shipment: Shipment, options, service_id):
    if not options:
        return None
    wanted = service_id or shipment.label_service_id
    option = shipping.pick(options, wanted)
    if service_id and option.id != int(service_id):
        raise DomainError("O serviço escolhido não está disponível para estes volumes. Escolha outro.")
    return option


def preview(shipment: Shipment, raw: list[dict], service_id=None) -> dict:
    """Valida e recota sem gravar nada."""
    _editable(shipment)
    volumes, warnings = normalize(shipment, raw)
    options = _options(shipment, volumes)
    option = _choose(shipment, options, service_id)
    return {"volumes": volumes, "warnings": warnings, "changes": changes(shipment, volumes, option),
            "options": [o.as_dict() for o in options], "service_id": option.id if option else None,
            "freight_cents": option.full_price_cents if option else None}


def confirm(shipment: Shipment, raw: list[dict], *, actor, service_id=None, accept_changes: bool = False,
            expected_cents: int | None = None) -> Shipment:
    """Grava os dados reais do envio. Com aviso ou diferença relevante, só com accept_changes."""
    require_role(actor, Roles.OPERACAO, Roles.GESTOR)
    data = preview(shipment, raw, service_id)
    relevant = [c for c in data["changes"] if c["relevant"]]
    if (relevant or data["warnings"]) and not accept_changes:
        raise ConflictError("Há diferenças em relação à compra. Confira e confirme para seguir.", code="packing_changes",
                            data={"changes": data["changes"], "warnings": data["warnings"],
                                  "freight_cents": data["freight_cents"], "service_id": data["service_id"]})
    if expected_cents is not None and data["freight_cents"] is not None and data["freight_cents"] > expected_cents:
        raise ConflictError("O frete mudou desde a última cotação. Confira o novo valor.", code="freight_changed",
                            data={"freight_cents": data["freight_cents"], "changes": data["changes"]})
    option = next((o for o in data["options"] if o["id"] == data["service_id"]), None)
    with transaction.atomic():
        locked = Shipment.objects.select_for_update().get(pk=shipment.pk)
        _editable(locked)
        if locked.packing_estimate is None:  # pedido antigo ou reenvio: guarda o que o motor sugeriu, para comparar
            locked.packing_estimate = {**suggestion(locked), "source": "conference"}
        locked.volumes.all().delete()
        ShipmentVolume.objects.bulk_create(ShipmentVolume(shipment=locked, **v) for v in data["volumes"])
        locked.packing_confirmed_at, locked.packing_confirmed_by = timezone.now(), actor
        locked.packing_quote_cents = data["freight_cents"]
        if option:
            locked.label_service_id, locked.service = option["id"], option["label"][:80]
        locked.save(update_fields=["packing_estimate", "packing_confirmed_at", "packing_confirmed_by",
                                   "packing_quote_cents", "label_service_id", "service", "updated_at"])
        audit(actor, "packing_confirmed", locked, changes={
            "volumes": [{k: v[k] for k in ("package_name", "gross_weight_g", "length_cm", "width_cm", "height_cm")}
                        for v in data["volumes"]],
            "service": option["label"] if option else "", "freight_cents": data["freight_cents"],
            "differences": data["changes"], "warnings": data["warnings"], "accepted": bool(accept_changes)})
        if not locked.labels.filter(canceled_at__isnull=False).exists():
            # Reemissão nunca é automática: o operador vê o novo valor e compra.
            from .printing import after_invoice_authorized

            transaction.on_commit(lambda: after_invoice_authorized(locked.pk))
    return locked


def reopen(shipment: Shipment, *, actor) -> Shipment:
    require_role(actor, Roles.OPERACAO, Roles.GESTOR)
    with transaction.atomic():
        locked = Shipment.objects.select_for_update().get(pk=shipment.pk)
        _editable(locked)
        if locked.packing_confirmed_at:
            locked.packing_confirmed_at = locked.packing_confirmed_by = locked.packing_quote_cents = None
            locked.save(update_fields=["packing_confirmed_at", "packing_confirmed_by", "packing_quote_cents", "updated_at"])
            audit(actor, "packing_reopened", locked)
    return locked


# ---------------------------------------------------------------- custo logístico


def costs(shipment: Shipment) -> dict:
    """Conta logística do envio. Etiqueta cancelada com reembolso pendente aparece à parte e não entra no custo final."""
    rows = list(shipment.labels.all())
    active = [r for r in rows if r.canceled_at is None]
    canceled = [r for r in rows if r.canceled_at is not None]
    volumes = list(shipment.volumes.all())
    refund = ShipmentLabel.Refund
    original = shipment.order_id and shipment.resend_of_id is None
    label_cents = sum(r.cost_cents for r in active)
    adjustments = sum(r.total_cents - r.cost_cents for r in active)
    package_cents = sum(v.package_cost_cents for v in volumes)
    protection_cents = sum(v.protection_cost_cents for v in volumes)
    lost = sum(r.lost_cents for r in canceled)
    return {
        "charged_cents": shipment.order.shipping_cents if original else 0,
        "estimated_cents": (shipment.order.shipping_quoted_cents or shipment.order.shipping_cents) if original else None,
        "requoted_cents": shipment.packing_quote_cents,
        "label_cents": label_cents, "adjustments_cents": adjustments, "package_cents": package_cents,
        "protection_cents": protection_cents,
        "canceled_cents": sum(r.total_cents for r in canceled if r.refund_status != refund.NONE),
        "refund_pending_cents": sum(r.refund_cents for r in canceled if r.refund_status == refund.PENDING),
        "refund_confirmed_cents": sum(r.refund_cents for r in canceled if r.refund_status == refund.CONFIRMED),
        "lost_cents": lost,
        "final_cents": label_cents + adjustments + package_cents + protection_cents + lost,
    }
