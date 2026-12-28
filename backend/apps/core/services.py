"""Serviços transversais: auditoria, parâmetros operacionais, papéis e alertas."""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from .models import AuditLog, OperationalAlert, OperationalSetting

# Valores padrão dos parâmetros. Podem ser alterados no painel sem mexer em código.
DEFAULT_SETTINGS: dict[str, tuple[Any, str]] = {
    "kit_models_max_active_per_plan": (5, "KIT-02: limite de modelos ativos por plano"),
    "variety_window_cycles": (3, "CUR-03: ciclos considerados para evitar repetição de SKU (pendente de aprovação)"),
    "cutoff_days_before_billing": (5, "ASS-01: dias antes da cobrança em que o ciclo fecha (pendente de aprovação)"),
    "dog_required_fields": (["name", "size", "weight_kg", "age"], "PET-01: campos obrigatórios para liberar curadoria"),
    "fiscal_required_for_shipping": (True, "FIS-01: exigir documento fiscal autorizado para expedir"),
    "refund_limit_cents_financeiro": (50000, "PAG-03: alçada de estorno do papel financeiro (centavos)"),
    "store_order_expiration_hours": (48, "Horas até cancelar pedido avulso não pago e liberar reserva"),
    "support_sla_hours": (48, "VIL-03: prazo de primeiro retorno do atendimento"),
    "subscriber_price_enabled": (True, "LOJ-02: aplicar preço de assinante para assinatura ativa e adimplente"),
    "payment_fee_rate": (0.035, "Gestão: taxa média do provedor de pagamento usada enquanto não há valor líquido real"),
    "low_stock_threshold": (5, "Gestão: o SKU aparece como estoque baixo quando tem esta quantidade disponível ou menos"),
    "food_recurring_discount_rate": (0.10, "Ração recorrente: desconto sobre o preço da ração quando o cliente escolhe "
                                           "receber todo mês (0,10 = 10%). Vale para novas recorrências; as já "
                                           "contratadas mantêm o valor aceito."),
    "food_recurring_discount_with_member_price": (True, "Ração recorrente: somar o desconto de recorrência ao preço de "
                                                        "membro do Club. Desligado, o membro paga o menor dos dois."),
    "payment_store_card_enabled": (True, "Pagamentos: aceitar cartão de crédito nas compras avulsas da loja"),
    "payment_store_pix_enabled": (True, "Pagamentos: aceitar Pix nas compras avulsas da loja"),
    "payment_recurring_card_enabled": (True, "Pagamentos: aceitar cartão de crédito nos planos do Club e na ração todo "
                                             "mês"),
    "payment_recurring_pix_enabled": (True, "Pagamentos: aceitar Pix (com Pix Automático) nos planos do Club e na "
                                            "ração todo mês"),
    "melhorenvio_quote_enabled": (False, "Frete: cotar no Melhor Envio no checkout da loja (transportadoras e prazos "
                                         "reais). Desligado, ou se o Melhor Envio não responder, vale o frete de "
                                         "reserva."),
    "shipping_reserve_price_cents": (2290, "Frete de reserva: valor cobrado quando o Melhor Envio está desligado ou não "
                                           "responde (loja e ração todo mês). As regras de frete grátis valem sobre ele."),
    "shipping_reserve_eta_days": (5, "Frete de reserva: prazo em dias úteis mostrado ao cliente"),
    "melhorenvio_handling_days": (1, "Frete: dias úteis de separação somados ao prazo da transportadora"),
    "packaging_default_tare_g": (130, "Embalagem: peso (g) somado ao volume quando nenhuma embalagem cadastrada serve para "
                                      "os produtos do pedido da loja"),
    "packing_quote_alternatives": (2, "Embalagem: quantas composições de embalagem o checkout cota para ficar com a mais "
                                      "barata (1 = só a melhor estimativa)"),
    "melhorenvio_allow_content_declaration": (False, "Etiqueta: permitir declaração de conteúdo sem NF-e em produção. "
                                                     "Decisão de 09/12/2026: desligado (etiqueta real exige NF-e)."),
    "melhorenvio_auto_ship_on_post": (True, "Rastreio: confirmar o envio sozinho (baixa de estoque e e-mail ao cliente) "
                                            "quando a transportadora registrar a postagem"),
    "home_banners_autoplay_seconds": (0, "Home da loja: segundos entre um banner e outro no carrossel (0 = só troca "
                                         "quando o cliente clica). Pausa sozinho com o mouse em cima ou foco."),
    "home_hero": ({}, "Site: título, texto e botões do topo da home quando não há banner da aba Home no ar "
                  "(editado em Marketing › Banners › Home)."),
    "store_promo_menu": ({}, "Loja: link Promoções no menu, no menu do celular e no rodapé (texto e quando aparece) "
                             "e o cabeçalho padrão da vitrine /promocoes. Editável em Banners da store › Promoções."),
    "purchase_tax_credits": ([], "Compras (D2): impostos da nota de compra que viram crédito e saem do custo. Valores "
                                 "possíveis: icms, pis, cofins, ipi. Simples Nacional: nenhum (IPI e ICMS ST entram no "
                                 "custo). Confirmar com o contador."),
    "purchase_auto_publish_prices": (False, "Compras (D12): publicar sozinho o preço sugerido pela nota quando o gestor "
                                            "aprova a nota. Desligado: o preço só muda pela proposta aprovada."),
    "packaging_consumption_enabled": (False, "Compras (D7): baixar insumos pela receita de embalagem a cada envio. Ligado, "
                                             "o resultado usa o consumo real e deixa de somar os custos de embalagem por "
                                             "box/pedido cadastrados em Custos."),
    "purchase_alert_cost_increase": (0.10, "Central de custos: alerta quando o custo de compra sobe mais que isto "
                                           "sobre o anterior (0,10 = 10%)."),
    "purchase_alert_margin_drop": (0.05, "Central de custos: alerta quando a margem bruta cai mais que isto (pontos, "
                                         "0,05 = 5 p.p.) por causa do custo novo."),
    "purchase_alert_low_turnover_days": (90, "Central de custos: estoque sem saída há mais dias que isto é baixo giro."),
    "purchase_alert_stock_capital_cents": (0, "Central de custos: alerta quando o capital em estoque passa deste valor "
                                              "(centavos; 0 = desligado)."),
    "purchase_alert_supplier_share": (0.5, "Central de custos: alerta quando um fornecedor concentra mais que isto das "
                                           "compras dos últimos 90 dias (0,5 = 50%)."),
    "delivery_day_enabled": (True, "Dia de receber: o assinante escolhe o dia do mês em que quer receber o box e a "
                                   "ração (mensal ou a cada 60 dias). A cobrança e o despacho são calculados a "
                                   "partir desse dia e do prazo do frete para o CEP."),
    "delivery_days_allowed": ([5, 10, 15, 20, 25], "Dia de receber: dias do mês que o assinante pode escolher (1 a 28)."),
    "delivery_min_days_after_purchase": (0, "Dia de receber: o dia escolhido precisa ser pelo menos estes dias depois do "
                                            "dia da compra (0 = o próprio dia da compra ou depois). Vale a partir do "
                                            "mês seguinte."),
    "delivery_prep_days_kit": (2, "Dia de receber: dias úteis de curadoria e montagem do box antes do despacho."),
    "delivery_prep_days_food": (1, "Dia de receber: dias úteis de separação da ração antes do despacho."),
    "delivery_payment_buffer_days": (2, "Dia de receber: dias corridos entre a cobrança e o início do preparo (tempo "
                                        "para um cartão recusado ou um Pix pago mais tarde)."),
    "delivery_change_min_days": (3, "Dia de receber: a troca do dia pelo cliente vale para cobranças a pelo menos "
                                    "estes dias de hoje; antes disso, a troca fica para o ciclo seguinte."),
    "on_demand_prep_days": (1, "Rações sob demanda: dias úteis de preparação na PetVila depois que o produto chega do "
                               "fornecedor. Somado ao prazo do fornecedor e do frete só na primeira entrega."),
    "on_demand_confirmation_days": (7, "Rações sob demanda: dias sem nova confirmação de disponibilidade do fornecedor "
                                       "até a ração aparecer como \"confirmar de novo\" no painel (não bloqueia a venda)."),
    "site_metrics_enabled": (True, "Medição do site: registra visitas, passos do funil e carrinhos (Visão geral › "
                                   "Visitas e funil). Desligar não muda nada para o cliente."),
    "conversion_tracking_enabled": (False, "Meta Ads: registra origem e conversões (Marketing › Campanhas › Meta Ads). "
                                           "Desligar para tudo de uma vez, sem mudar nada na compra."),
    "originals_enabled": (False, "PetVila Originals: exibir, vender e usar na curadoria. Desligado até haver produto "
                                 "próprio disponível; o cadastro dos Originals é preservado."),
}


def get_setting(key: str, default: Any = None) -> Any:
    try:
        return OperationalSetting.objects.get(key=key).value
    except OperationalSetting.DoesNotExist:
        if key in DEFAULT_SETTINGS:
            return DEFAULT_SETTINGS[key][0]
        return default


def low_stock_threshold() -> int:
    """Configurações › Estoque baixo: SKU com até este número de unidades disponíveis aparece como estoque baixo."""
    try:
        return max(0, int(get_setting("low_stock_threshold")))
    except (TypeError, ValueError):
        return int(DEFAULT_SETTINGS["low_stock_threshold"][0])


def ensure_default_settings() -> None:
    for key, (value, description) in DEFAULT_SETTINGS.items():
        OperationalSetting.objects.get_or_create(key=key, defaults={"value": value, "description": description})


def audit(actor, action: str, obj, reason: str = "", changes: dict | None = None) -> AuditLog:
    if actor is not None and not getattr(actor, "is_authenticated", False):
        actor = None
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        object_type=obj._meta.label if hasattr(obj, "_meta") else type(obj).__name__,
        object_id=str(getattr(obj, "pk", "")),
        object_repr=str(obj)[:255],
        reason=reason or "",
        changes=changes or {},
    )


def raise_alert(kind: str, title: str, *, detail: str = "", obj=None, dedupe_key: str | None = None) -> OperationalAlert:
    data = dict(kind=kind, title=title[:200], detail=detail)
    if obj is not None:
        data["object_type"] = obj._meta.label
        data["object_id"] = str(obj.pk)
    if dedupe_key:
        existing = OperationalAlert.objects.filter(dedupe_key=dedupe_key).first()
        if existing:
            return existing
        try:
            with transaction.atomic():
                return OperationalAlert.objects.create(dedupe_key=dedupe_key, **data)
        except IntegrityError:
            return OperationalAlert.objects.get(dedupe_key=dedupe_key)
    return OperationalAlert.objects.create(**data)


# ---------- Papéis (ADM-02) ----------
class Roles:
    GESTOR = "gestor"
    CURADOR = "curador"
    OPERACAO = "operacao"
    ATENDIMENTO = "atendimento"
    FINANCEIRO = "financeiro"

    ALL = [GESTOR, CURADOR, OPERACAO, ATENDIMENTO, FINANCEIRO]


def has_role(user, *roles: str) -> bool:
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name__in=roles).exists()


class PermissionDeniedError(Exception):
    pass


def require_role(user, *roles: str) -> None:
    if not has_role(user, *roles):
        raise PermissionDeniedError(
            "Seu papel não permite esta ação. Necessário: " + ", ".join(roles)
        )


def format_brl(cents: int | None) -> str:
    if cents is None:
        return "—"
    value = f"{cents / 100:,.2f}"
    return "R$ " + value.replace(",", "X").replace(".", ",").replace("X", ".")
