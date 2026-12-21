"""Cadastros do painel de gestão: custos da operação, campanhas, cupons e cenários de projeção."""

from __future__ import annotations

from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.core.models import TimeStampedModel


def month_start(d: date) -> date:
    return d.replace(day=1)


class CostItem(TimeStampedModel):
    """Custo da operação: fonte única dos custos usados no resultado, na precificação e no simulador.

    O tipo (`kind`) é a incidência, isto é, como o custo entra no resultado do mês:
    - fixed: valor mensal enquanto estiver vigente;
    - one_off: valor único no mês de início;
    - per_box: valor por box (ciclo de kit) pago no mês;
    - per_order: valor por pedido da loja pago no mês;
    - per_item: valor por unidade de produto vendida na loja (fixo e/ou % do valor do item);
    - per_shipment: valor por envio de box (o real da etiqueta, quando existe; senão este valor como estimativa);
    - per_charge: valor por cobrança paga (fixo e/ou % da cobrança), opcionalmente só de um meio de pagamento;
    - per_invoice: valor por nota fiscal emitida pelo emissor, com franquia mensal opcional;
    - percent_revenue: percentual da receita bruta do mês (da operação escolhida).

    Fixo ou variável sai da incidência: fixed e one_off são fixos; o resto é variável.
    """

    class Category(models.TextChoices):
        TEAM = "team", "Equipe e pró-labore"
        RENT = "rent", "Aluguel e estrutura"
        TECH = "tech", "Tecnologia e sistemas"
        MARKETING = "marketing", "Marketing"
        PACKAGING = "packaging", "Embalagem"
        LOGISTICS = "logistics", "Frete e logística"
        TAXES = "taxes", "Impostos"
        FEES = "fees", "Taxas e tarifas"
        FISCAL = "fiscal", "Emissão fiscal"
        SERVICES = "services", "Serviços (contador, jurídico)"
        COMMISSIONS = "commissions", "Comissões"
        LOSSES = "losses", "Perdas e devoluções"
        OTHER = "other", "Outros"

    class Kind(models.TextChoices):
        FIXED = "fixed", "Fixo mensal"
        ONE_OFF = "one_off", "Pontual (uma vez)"
        PER_BOX = "per_box", "Por box enviado"
        PER_ORDER = "per_order", "Por pedido da loja"
        PER_ITEM = "per_item", "Por produto vendido na loja"
        PER_SHIPMENT = "per_shipment", "Por envio de box"
        PER_CHARGE = "per_charge", "Por cobrança"
        PER_INVOICE = "per_invoice", "Por nota fiscal"
        PERCENT_REVENUE = "percent_revenue", "% da receita bruta"

    class Operation(models.TextChoices):
        ALL = "all", "Todas as operações"
        SUBSCRIPTIONS = "subscriptions", "Assinaturas"
        STORE = "store", "Loja"
        CORPORATE = "corporate", "Corporativo"

    class ValueFormat(models.TextChoices):
        MONEY = "money", "Valor em R$"
        PERCENT = "percent", "Percentual"
        COMPOSITE = "composite", "Composto (% + R$)"

    class PaymentMethod(models.TextChoices):
        ANY = "", "Qualquer meio"
        PIX = "PIX", "Pix"
        CREDIT_CARD = "CREDIT_CARD", "Cartão de crédito"
        BOLETO = "BOLETO", "Boleto"

    class Allocation(models.TextChoices):
        CORPORATE = "corporate", "Manter inteiro no Corporativo"
        MANUAL = "manual", "Percentual manual"
        ORDERS = "orders", "Quantidade de pedidos (boxes + pedidos da loja)"
        REVENUE = "revenue", "Faturamento proporcional"
        UNITS = "units", "Assinaturas ativas + pedidos avulsos"

    FIXED_KINDS = ("fixed", "one_off")
    SHARED_OPERATIONS = ("all", "corporate")
    PERCENT_KINDS = ("percent_revenue", "per_charge", "per_item")

    name = models.CharField("nome", max_length=120)
    description = models.CharField("descrição", max_length=255, blank=True)
    category = models.CharField("categoria", max_length=20, choices=Category.choices, default=Category.OTHER)
    kind = models.CharField("incidência", max_length=20, choices=Kind.choices, default=Kind.FIXED)
    operation = models.CharField("operação", max_length=20, choices=Operation.choices, default=Operation.ALL)
    value_format = models.CharField("formato", max_length=12, choices=ValueFormat.choices, default=ValueFormat.MONEY)
    amount_cents = models.PositiveIntegerField("valor (centavos)", default=0, help_text="Para % da receita, deixe 0.")
    rate_bp = models.PositiveIntegerField("percentual (centésimos de %)", default=0,
                                          help_text="600 = 6,00%. Usado no formato percentual ou composto.")
    payment_method = models.CharField("meio de pagamento", max_length=20, choices=PaymentMethod.choices, blank=True,
                                      default="", help_text="Só para custo por cobrança. Vazio = qualquer meio.")
    included_quantity = models.PositiveIntegerField(
        "franquia mensal", null=True, blank=True,
        help_text="Quantidade incluída por mês que não paga (ex.: 100 notas no plano do emissor).")
    is_optional = models.BooleanField(
        "opcional", default=False,
        help_text="Não entra no resultado realizado: só quando ligado na precificação ou no simulador (ex.: antecipação).")
    plan = models.ForeignKey("plans.Plan", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             verbose_name="só para o box", help_text="Só para custo por box. Vazio = todos os boxes.")
    starts_on = models.DateField("vigente a partir de")
    ends_on = models.DateField("vigente até", null=True, blank=True)
    notes = models.TextField("observações", blank=True)
    is_active = models.BooleanField("ativo", default=True)
    allocation_method = models.CharField(
        "rateio gerencial", max_length=12, choices=Allocation.choices, default=Allocation.CORPORATE,
        help_text="Só para custo fixo compartilhado (Corporativo ou Todas). Não muda preço publicado.")
    allocation_subscriptions_bp = models.PositiveIntegerField(
        "parte das Assinaturas no rateio manual (centésimos de %)", default=0,
        help_text="Só no rateio manual. 3000 = 30% Assinaturas e 70% Loja (a soma é sempre 100%).")
    previous = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="valor anterior",
                                 help_text="Quando um novo valor substitui outro a partir de uma data.")

    class Meta:
        verbose_name = "custo da operação"
        verbose_name_plural = "custos da operação"
        ordering = ["category", "name"]

    def __str__(self):
        return self.name

    @property
    def nature(self) -> str:
        return "fixed" if self.kind in self.FIXED_KINDS else "variable"

    def clean(self):
        if self.ends_on and self.starts_on and self.ends_on < self.starts_on:
            raise ValidationError("A data final não pode ser antes do início.")
        if self.kind == self.Kind.PERCENT_REVENUE:
            self.value_format = self.ValueFormat.PERCENT
        if self.kind not in self.PERCENT_KINDS and self.value_format != self.ValueFormat.MONEY:
            raise ValidationError("Percentual só vale para custos por cobrança, por produto vendido ou % da receita.")
        if self.value_format == self.ValueFormat.PERCENT and not self.rate_bp:
            raise ValidationError("Informe o percentual.")
        if self.value_format == self.ValueFormat.COMPOSITE and not (self.rate_bp and self.amount_cents):
            raise ValidationError("No formato composto, informe o percentual e o valor em R$.")
        if self.payment_method and self.kind != self.Kind.PER_CHARGE:
            raise ValidationError("Meio de pagamento só se aplica a custo por cobrança.")
        if self.plan_id and self.kind not in (self.Kind.PER_BOX, self.Kind.PER_SHIPMENT):
            raise ValidationError("Escolher um box só vale para custo por box ou por envio de box.")
        shared_fixed = self.kind in self.FIXED_KINDS and self.operation in self.SHARED_OPERATIONS
        if self.allocation_method != self.Allocation.CORPORATE and not shared_fixed:
            raise ValidationError("Rateio só vale para custo fixo compartilhado (operação Corporativo ou Todas). "
                                  "Custos variáveis já entram na operação que os gerou.")
        if self.allocation_method == self.Allocation.MANUAL and not (0 <= self.allocation_subscriptions_bp <= 10000):
            raise ValidationError("A parte das Assinaturas precisa ficar entre 0% e 100%; a Loja fica com o resto.")
        if self.kind == self.Kind.PER_SHIPMENT and self.operation not in (self.Operation.SUBSCRIPTIONS,):
            raise ValidationError("Custo por envio vale para os boxes (operação Assinaturas). "
                                  "O frete da loja já entra pelo valor real da etiqueta ou da cotação.")

    def save(self, *args, **kwargs):
        # Mantém os campos de valor coerentes com o formato (o que não se aplica fica zerado).
        if self.kind == self.Kind.PERCENT_REVENUE:
            self.value_format = self.ValueFormat.PERCENT
        if self.value_format == self.ValueFormat.MONEY:
            self.rate_bp = 0
        elif self.value_format == self.ValueFormat.PERCENT:
            self.amount_cents = 0
        if self.allocation_method != self.Allocation.MANUAL:
            self.allocation_subscriptions_bp = 0
        super().save(*args, **kwargs)

    def rule(self):
        from .fincalc import CostRule

        return CostRule(amount_cents=self.amount_cents, rate_bp=self.rate_bp, included_quantity=self.included_quantity)

    def snapshot(self) -> dict:
        """Campos que contam no histórico (valor anterior × novo)."""
        return {
            "name": self.name, "description": self.description, "category": self.category, "kind": self.kind,
            "operation": self.operation, "value_format": self.value_format, "amount_cents": self.amount_cents,
            "rate_bp": self.rate_bp, "payment_method": self.payment_method, "included_quantity": self.included_quantity,
            "is_optional": self.is_optional, "plan": self.plan_id, "allocation_method": self.allocation_method,
            "allocation_subscriptions_bp": self.allocation_subscriptions_bp,
            "starts_on": self.starts_on.isoformat() if self.starts_on else None,
            "ends_on": self.ends_on.isoformat() if self.ends_on else None,
            "notes": self.notes, "is_active": self.is_active,
        }

    def active_in(self, month: date) -> bool:
        """Vigente em algum dia do mês."""
        if not self.is_active:
            return False
        first = month_start(month)
        if self.kind == self.Kind.ONE_OFF:
            return month_start(self.starts_on) == first
        if month_start(self.starts_on) > first:
            return False
        return not (self.ends_on and self.ends_on < first)


class CostItemChange(models.Model):
    """Histórico de um custo: valor anterior, novo valor, quem, quando, justificativa e vigência."""

    class Action(models.TextChoices):
        CREATED = "created", "Cadastrado"
        CHANGED = "changed", "Alterado"
        NEW_VALUE = "new_value", "Novo valor a partir de uma data"
        DEACTIVATED = "deactivated", "Desativado"
        REACTIVATED = "reactivated", "Reativado"
        DELETED = "deleted", "Excluído"

    cost_item = models.ForeignKey(CostItem, null=True, blank=True, on_delete=models.SET_NULL, related_name="changes",
                                  verbose_name="custo")
    cost_name = models.CharField("custo", max_length=120)
    action = models.CharField("ação", max_length=20, choices=Action.choices)
    before = models.JSONField("antes", null=True, blank=True)
    after = models.JSONField("depois", null=True, blank=True)
    reason = models.CharField("justificativa", max_length=500, blank=True)
    effective_from = models.DateField("vale a partir de", null=True, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+", verbose_name="quem")
    created_at = models.DateTimeField("quando", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "alteração de custo"
        verbose_name_plural = "histórico de custos"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.cost_name} · {self.get_action_display()}"

    @property
    def changed_fields(self) -> list[str]:
        before, after = self.before or {}, self.after or {}
        return [k for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]


class Campaign(TimeStampedModel):
    class Channel(models.TextChoices):
        INSTAGRAM = "instagram", "Instagram"
        TIKTOK = "tiktok", "TikTok"
        META_ADS = "meta_ads", "Meta Ads"
        GOOGLE = "google", "Google"
        INFLUENCER = "influencer", "Influenciador"
        WHATSAPP = "whatsapp", "WhatsApp"
        EMAIL = "email", "E-mail"
        EVENT = "event", "Evento / ação local"
        OTHER = "other", "Outro"

    class Status(models.TextChoices):
        PLANNED = "planned", "Planejada"
        ACTIVE = "active", "No ar"
        PAUSED = "paused", "Pausada"
        FINISHED = "finished", "Encerrada"

    name = models.CharField("nome", max_length=120)
    channel = models.CharField("canal", max_length=20, choices=Channel.choices, default=Channel.INSTAGRAM)
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.PLANNED)
    objective = models.CharField("objetivo", max_length=200, blank=True)
    starts_on = models.DateField("início")
    ends_on = models.DateField("fim", null=True, blank=True)
    budget_cents = models.PositiveIntegerField("orçamento (centavos)", default=0)
    spent_cents = models.PositiveIntegerField("investido até agora (centavos)", default=0)
    target_subscriptions = models.PositiveIntegerField("meta de novas assinaturas", default=0)
    utm_campaign = models.SlugField("utm_campaign", max_length=80, blank=True)
    notes = models.TextField("observações", blank=True)

    # QR Code / link da campanha: o QR impresso aponta para /q/<qr_code>, que registra a leitura e leva ao destino
    # com as UTMs. Assim o destino pode mudar depois da placa impressa.
    qr_code = models.SlugField("código curto do QR", max_length=40, unique=True, null=True, blank=True)
    destination = models.CharField("destino do link", max_length=200, default="/planos",
                                   help_text="Caminho da loja, ex.: /planos (página do Club), /loja ou /.")
    lead_capture = models.BooleanField("convidar quem chega a deixar o contato", default=True)
    lead_title = models.CharField("título do convite", max_length=120, blank=True)
    lead_text = models.CharField("texto do convite", max_length=300, blank=True)
    lead_coupon = models.ForeignKey("Coupon", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                    verbose_name="cupom entregue ao lead",
                                    help_text="Cupom da loja avulsa. Não vale para assinatura.")
    lead_gift = models.CharField("brinde para quem assinar", max_length=160, blank=True,
                                 help_text="Ex.: um petisco extra no primeiro box. Fica anotado no lead.")
    subscription_discount_bp = models.PositiveIntegerField(
        "desconto na assinatura do box (centésimos de %)", default=0,
        help_text="2000 = 20%. Vale para quem chega pela campanha (QR ou link) e assina o box. Exceção à regra de "
                  "assinatura sem cupom, só para esta campanha.")
    subscription_discount_months = models.PositiveSmallIntegerField(
        "meses com o desconto na assinatura", default=0,
        help_text="0 = enquanto durar a assinatura (decisão do Felipe, 14/12/2026). 1 = só o primeiro box. "
                  "Com prazo, a mensalidade volta ao preço cheio sozinha.")

    class Meta:
        verbose_name = "campanha"
        verbose_name_plural = "campanhas"
        ordering = ["-starts_on", "name"]

    def __str__(self):
        return self.name

    def clean(self):
        if self.ends_on and self.ends_on < self.starts_on:
            raise ValidationError("O fim da campanha não pode ser antes do início.")

    def months(self) -> list[date]:
        """Meses cobertos pela campanha (para ratear o investimento no resultado)."""
        start = month_start(self.starts_on)
        end = month_start(self.ends_on or self.starts_on)
        out, cur = [], start
        while cur <= end and len(out) < 36:
            out.append(cur)
            cur = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
        return out


class Coupon(TimeStampedModel):
    """Cupom de desconto. Vale na loja avulsa, na assinatura do Club ou nas duas (escolha no /admin).
    O desconto é calculado no servidor (nunca confiamos no navegador)."""

    class Kind(models.TextChoices):
        PERCENT = "percent", "% sobre os produtos"
        FIXED = "fixed", "Valor fixo"
        FREE_SHIPPING = "free_shipping", "Frete grátis"

    code = models.CharField("código", max_length=40, unique=True, help_text="Ex.: VILA10. Guardado em maiúsculas.")
    campaign = models.ForeignKey(Campaign, null=True, blank=True, on_delete=models.SET_NULL, related_name="coupons",
                                 verbose_name="campanha")
    description = models.CharField("descrição interna", max_length=200, blank=True)
    kind = models.CharField("tipo", max_length=20, choices=Kind.choices, default=Kind.PERCENT)
    percent_bp = models.PositiveIntegerField("percentual (centésimos de %)", default=0, help_text="1000 = 10%.")
    amount_cents = models.PositiveIntegerField("valor fixo (centavos)", default=0)
    min_order_cents = models.PositiveIntegerField("pedido mínimo em produtos (centavos)", default=0)
    max_discount_cents = models.PositiveIntegerField("desconto máximo (centavos)", null=True, blank=True)
    valid_from = models.DateTimeField("válido a partir de", null=True, blank=True)
    valid_until = models.DateTimeField("válido até", null=True, blank=True)
    max_uses = models.PositiveIntegerField("limite total de usos", null=True, blank=True)
    max_uses_per_customer = models.PositiveIntegerField("limite por cliente", default=1)
    first_order_only = models.BooleanField("só na primeira compra", default=False)
    combine_with_member_price = models.BooleanField(
        "vale junto com o preço de membro", default=False,
        help_text="Desligado: membros do Club já pagam preço de membro e o cupom não se aplica a eles. "
                  "Ligado: o cupom desconta em cima do preço de membro.",
    )
    valid_in_store = models.BooleanField("vale na loja avulsa", default=True)
    valid_in_club = models.BooleanField(
        "vale na assinatura do Club", default=False,
        help_text="Desconta na mensalidade do box (% ou valor fixo por box). Não soma com o desconto de campanha do QR.",
    )
    club_months = models.PositiveSmallIntegerField(
        "mensalidades com desconto", default=1,
        help_text="Na assinatura: 1 = só a primeira mensalidade; 0 = todas, enquanto durar a assinatura; N = as N primeiras.",
    )
    is_active = models.BooleanField("ativo", default=True)

    class Meta:
        verbose_name = "cupom"
        verbose_name_plural = "cupons"
        ordering = ["-created_at"]

    def __str__(self):
        return self.code

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        super().save(*args, **kwargs)

    def clean(self):
        if self.kind == self.Kind.PERCENT and not (0 < self.percent_bp <= 10000):
            raise ValidationError("Informe um percentual entre 0,01% e 100%.")
        if self.kind == self.Kind.FIXED and not self.amount_cents:
            raise ValidationError("Informe o valor do desconto.")
        if self.valid_from and self.valid_until and self.valid_until <= self.valid_from:
            raise ValidationError("A validade final precisa ser depois do início.")
        if not (self.valid_in_store or self.valid_in_club):
            raise ValidationError("Escolha onde o cupom vale: loja avulsa, assinatura do Club ou as duas.")
        if self.valid_in_club and self.kind == self.Kind.FREE_SHIPPING:
            raise ValidationError("Frete grátis vale só na loja avulsa. Na assinatura, use % ou valor fixo.")


class ProjectionScenario(TimeStampedModel):
    """Cenário salvo da calculadora de projeção (as contas são feitas na tela; aqui só guardamos as premissas)."""

    name = models.CharField("nome", max_length=120)
    inputs = models.JSONField("premissas", default=dict)
    notes = models.TextField("observações", blank=True)
    # Cenário que a Visão geral do Financeiro usa no "Projetado". No máximo um marcado; nenhum = base padrão.
    use_in_overview = models.BooleanField("usar na visão geral", default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = "cenário de projeção"
        verbose_name_plural = "cenários de projeção"
        ordering = ["-updated_at"]

    def __str__(self):
        return self.name



class AgentApiKey(TimeStampedModel):
    """Chave de API de um agente de IA (Paperclip) para a API do painel (/api/v1/admin/).

    Cada chave tem a própria conta de serviço, sem senha, com os papéis da equipe escolhidos pelo administrador
    principal: o que ela lê segue as mesmas regras de papel do painel. Nenhuma escrita é aplicada direto: com
    `can_request_changes`, cada escrita vira um pedido de alteração que só é aplicado depois da aprovação do
    administrador principal. Guardamos só o hash da chave: o valor aparece uma única vez, na criação.
    """

    PREFIX = "pvk"

    name = models.CharField("nome", max_length=80)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="agent_api_key",
                                verbose_name="conta de serviço")
    key_id = models.CharField("identificador", max_length=16, unique=True)
    key_hash = models.CharField("hash da chave", max_length=64)
    can_request_changes = models.BooleanField("pode propor alterações", default=False)
    is_active = models.BooleanField("ativa", default=True)
    last_used_at = models.DateTimeField("último uso", null=True, blank=True)
    revoked_at = models.DateTimeField("revogada em", null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        verbose_name = "chave de API de agente"
        verbose_name_plural = "chaves de API de agentes"
        ordering = ["-is_active", "name"]

    def __str__(self):
        return f"{self.name} ({self.PREFIX}_{self.key_id}…)"


class AgentChangeRequest(TimeStampedModel):
    """Escrita pedida por uma chave de agente, guardada até o administrador principal aprovar ou recusar.

    Ao aprovar, a mesma chamada é executada na API do painel em nome da conta de serviço do agente (com os papéis
    dela) e o resultado fica registrado aqui.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Aguardando aprovação"
        APPLIED = "applied", "Aprovada e aplicada"
        FAILED = "failed", "Aprovada, mas falhou"
        REJECTED = "rejected", "Recusada"

    key = models.ForeignKey(AgentApiKey, on_delete=models.PROTECT, related_name="change_requests",
                            verbose_name="chave")
    method = models.CharField("método", max_length=8)
    path = models.CharField("caminho", max_length=300)
    query_string = models.CharField("parâmetros", max_length=500, blank=True)
    content_type = models.CharField("formato", max_length=20, default="json")
    payload = models.JSONField("dados", default=dict, blank=True)
    reason = models.CharField("motivo informado pelo agente", max_length=500, blank=True)
    status = models.CharField("situação", max_length=10, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    decided_at = models.DateTimeField("decidida em", null=True, blank=True)
    decision_note = models.CharField("observação da decisão", max_length=500, blank=True)
    result_status = models.PositiveSmallIntegerField("código do resultado", null=True, blank=True)
    result = models.JSONField("resultado", null=True, blank=True)

    class Meta:
        verbose_name = "pedido de alteração de agente"
        verbose_name_plural = "pedidos de alteração de agentes"
        ordering = ["-created_at"]

    def __str__(self):
        return f"#{self.pk} {self.method} {self.path}"


class AgentChangeFile(models.Model):
    """Arquivo (ex.: foto de produto) enviado junto de um pedido de alteração."""

    change_request = models.ForeignKey(AgentChangeRequest, on_delete=models.CASCADE, related_name="files")
    field = models.CharField("campo", max_length=60)
    file = models.FileField("arquivo", upload_to="agent-requests/")
    original_name = models.CharField("nome original", max_length=200, blank=True)


class PurgeSnapshot(TimeStampedModel):
    """Cópia completa (JSON no formato do loaddata) do que uma exclusão definitiva apagou (produtos de teste ou o
    cadastro de um cliente)."""

    class Kind(models.TextChoices):
        PRODUCTS = "products", "Produtos de teste"
        CUSTOMER = "customer", "Cadastro de cliente"
        ORDER = "order", "Pedido de teste"
        KIT = "kit", "Kit de teste"

    kind = models.CharField("tipo", max_length=20, choices=Kind.choices, default=Kind.PRODUCTS)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+", verbose_name="quem excluiu")
    products = models.JSONField("produtos", default=list)
    summary = models.JSONField("resumo", default=dict)
    data = models.TextField("registros apagados (JSON)")

    class Meta:
        verbose_name = "cópia de exclusão definitiva"
        verbose_name_plural = "cópias de exclusões definitivas"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Exclusão definitiva nº {self.pk}"


COLOR_FIELDS = ("bg_color", "text_color", "emphasis_color", "button_color", "button_text_color")


class HomeBanner(TimeStampedModel):
    """Banner da store (carrossel). Cada um pertence a uma seção da loja (home, loja, club…); na seção Loja pode
    valer para a loja toda ou só para um departamento. Editado em /admin/banners; a loja lê os ativos e vigentes,
    em ordem, da seção da página."""

    class Section(models.TextChoices):
        HOME = "home", "Home"
        LOJA = "loja", "Loja e departamentos"
        CLUB = "club", "Club (boxes)"
        PRODUTO = "produto", "Página de produto"
        CARRINHO = "carrinho", "Carrinho"
        AJUDA = "ajuda", "Ajuda"
        MINHA_VILA = "minha_vila", "Minha Vila"
        PROMOCOES = "promocoes", "Promoções"

    class Theme(models.TextChoices):
        PATINHA = "patinha", "Patinha (laranja)"
        TERRA = "terra", "Terra (marrom)"
        CHAMEGO = "chamego", "Chamego (creme)"

    class Visual(models.TextChoices):
        BOXES = "boxes", "Arte das caixas PetVila"
        PHOTO_ROUND = "photo_round", "Foto em círculo"
        PHOTO = "photo", "Foto livre (PNG recortado fica melhor)"
        NONE = "none", "Nenhuma (só texto, bom com imagem de fundo)"

    name = models.CharField("nome interno", max_length=80, help_text="Só aparece no painel.")
    section = models.CharField("seção da loja", max_length=20, choices=Section.choices, default=Section.HOME,
                               db_index=True)
    department = models.SlugField("departamento", max_length=50, blank=True,
                                  help_text="Só na seção Loja: vazio = a loja toda; com o departamento, só nele "
                                            "(e nas subcategorias dele).")
    is_active = models.BooleanField("ativo", default=True)
    position = models.PositiveSmallIntegerField("ordem", default=0)
    starts_at = models.DateTimeField("exibir a partir de", null=True, blank=True)
    ends_at = models.DateTimeField("exibir até", null=True, blank=True)
    title = models.CharField("título", max_length=80)
    emphasis = models.CharField("destaque do título", max_length=40, blank=True,
                                help_text="Parte final do título, em outra cor. Ex.: ama.")
    intro = models.CharField("chamada", max_length=90, blank=True)
    description = models.CharField("texto", max_length=240, blank=True)
    cta_label = models.CharField("texto do botão", max_length=40)
    cta_url = models.CharField("link do botão", max_length=300,
                               help_text="Página da loja (ex.: /loja?section=mordedores) ou endereço completo https://…")
    secondary_label = models.CharField("link secundário: texto", max_length=40, blank=True)
    secondary_url = models.CharField("link secundário: endereço", max_length=300, blank=True)
    theme = models.CharField("cores", max_length=20, choices=Theme.choices, default=Theme.PATINHA)
    visual = models.CharField("imagem do banner", max_length=20, choices=Visual.choices, default=Visual.BOXES)
    image = models.ImageField("foto", upload_to="banners/", blank=True)
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                verbose_name="usar a foto do produto",
                                help_text="Sem foto enviada, o banner usa a foto principal deste produto.")
    image_alt = models.CharField("descrição da foto (acessibilidade)", max_length=160, blank=True)
    # Cores livres (#rrggbb). Vazias = as do conjunto escolhido em "cores".
    bg_color = models.CharField("cor do fundo", max_length=7, blank=True)
    text_color = models.CharField("cor do texto", max_length=7, blank=True)
    emphasis_color = models.CharField("cor do destaque", max_length=7, blank=True)
    button_color = models.CharField("cor do botão", max_length=7, blank=True)
    button_text_color = models.CharField("cor do texto do botão", max_length=7, blank=True)
    background_image = models.ImageField("imagem de fundo", upload_to="banners/", blank=True,
                                         help_text="Cobre o banner inteiro, atrás do texto.")
    background_image_mobile = models.ImageField("imagem de fundo no celular", upload_to="banners/", blank=True,
                                                help_text="Opcional. Vertical, para telas estreitas.")
    campaign = models.ForeignKey(Campaign, null=True, blank=True, on_delete=models.SET_NULL, related_name="banners",
                                 verbose_name="campanha de marketing")

    class Meta:
        verbose_name = "banner da store"
        verbose_name_plural = "banners da store"
        ordering = ["position", "id"]

    def __str__(self):
        return self.name

    def clean(self):
        if self.section != self.Section.LOJA and self.department:
            raise ValidationError("Departamento só vale para banners da seção Loja.")
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError("O fim da exibição precisa ser depois do início.")
        for label, url in (("do botão", self.cta_url), ("secundário", self.secondary_url)):
            if url and not (url.startswith("/") and not url.startswith("//") or url.startswith("https://")):
                raise ValidationError(f"O link {label} precisa começar com / (página da loja) ou https://.")
        import re

        for f in COLOR_FIELDS:
            value = getattr(self, f)
            if value and not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                raise ValidationError(f"Cor inválida em {self._meta.get_field(f).verbose_name}: use o formato #rrggbb.")
        if bool(self.secondary_label) != bool(self.secondary_url):
            raise ValidationError("Preencha o texto e o endereço do link secundário, ou deixe os dois vazios.")

    @property
    def picture(self) -> str:
        """Foto que a loja mostra: a enviada; sem ela, a principal do produto escolhido."""
        if self.image:
            return self.image.url
        if self.product_id and self.product and self.product.is_active:
            return self.product.picture
        return ""

    @property
    def needs_picture(self) -> bool:
        return self.visual in (self.Visual.PHOTO_ROUND, self.Visual.PHOTO)

    def is_live(self, now=None) -> bool:
        from django.utils import timezone

        now = now or timezone.now()
        if not self.is_active:
            return False
        if self.starts_at and now < self.starts_at:
            return False
        if self.ends_at and now >= self.ends_at:
            return False
        return not self.needs_picture or bool(self.picture)


class PriceProposal(models.Model):
    """Proposta de preço de um produto (SKU): o financeiro propõe, o gestor aprova e publica.

    Só ao publicar o SKU muda. Guarda o antes, o proposto e a análise de margem do momento da proposta.
    """

    FIELDS = ("price_cents", "member_price_cents", "promo_price_cents", "promo_starts_at", "promo_ends_at",
              "min_price_cents")

    class Status(models.TextChoices):
        DRAFT = "draft", "Rascunho"
        IN_REVIEW = "in_review", "Em revisão"
        APPROVED = "approved", "Aprovada"
        PUBLISHED = "published", "Publicada"
        REJECTED = "rejected", "Recusada"
        ARCHIVED = "archived", "Arquivada"

    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="price_proposals", verbose_name="SKU")
    status = models.CharField("situação", max_length=12, choices=Status.choices, default=Status.DRAFT)
    current = models.JSONField("preços quando foi proposta", default=dict)
    proposed = models.JSONField("preços propostos", default=dict)
    analysis = models.JSONField("análise de margem", default=dict, blank=True)
    reason = models.TextField("justificativa", blank=True)
    decision_note = models.TextField("observação da decisão", blank=True)
    # Venda abaixo do custo (campanha de aquisição): só por proposta, com justificativa e aprovação do gestor.
    allows_loss = models.BooleanField("venda abaixo do custo", default=False)
    loss_reason = models.TextField("justificativa da venda abaixo do custo", blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="proposta por")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="decidida por")
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+", verbose_name="publicada por")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "proposta de preço"
        verbose_name_plural = "propostas de preço"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Proposta #{self.pk} · {self.sku}"


class BoxAdvantageSnapshot(models.Model):
    """Retrato diário da vantagem comercial de um box (PDR Precificação, fase 2): economia por modalidade e base."""

    plan = models.ForeignKey("plans.Plan", on_delete=models.CASCADE, related_name="+", verbose_name="box")
    day = models.DateField("dia")
    data = models.JSONField("análise", default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "retrato da vantagem do box"
        verbose_name_plural = "retratos da vantagem dos boxes"
        constraints = [models.UniqueConstraint(fields=["plan", "day"], name="box_advantage_snapshot_unique_day")]
        ordering = ["-day"]

    def __str__(self) -> str:
        return f"{self.plan_id} {self.day}"
