from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class FiscalDocument(TimeStampedModel):
    """
    FIS-01/02. Enquanto não houver emissor homologado, o procedimento é assistido:
    o financeiro emite no sistema fiscal e registra aqui número, chave e situação.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pendente de emissão"
        PROCESSING = "processing", "Em processamento na SEFAZ"
        AUTHORIZED = "authorized", "Autorizado"
        REJECTED = "rejected", "Rejeitado"
        CANCELED = "canceled", "Cancelado"
        NOT_REQUIRED = "not_required", "Não aplicável (decisão fiscal registrada)"

    class Procedure(models.TextChoices):
        ASSISTED = "assisted", "Procedimento assistido"
        PROVIDER = "provider", "Emissor integrado"

    shipment = models.ForeignKey("logistics.Shipment", on_delete=models.PROTECT, related_name="fiscal_documents")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.PENDING)
    procedure = models.CharField("procedimento", max_length=20, choices=Procedure.choices, default=Procedure.ASSISTED)
    document_type = models.CharField("documento", max_length=20, default="NF-e")
    number = models.CharField("número", max_length=20, blank=True)
    series = models.CharField("série", max_length=5, blank=True)
    access_key = models.CharField("chave de acesso", max_length=60, blank=True)
    file_url = models.URLField("arquivo (PDF/XML)", max_length=500, blank=True)
    amount_cents = models.PositiveIntegerField("valor (centavos)", default=0)
    rejection_reason = models.TextField("motivo da rejeição", blank=True)
    decision_note = models.TextField("registro da decisão fiscal", blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Emissão pelo emissor integrado (Focus NFe). Vazios quando a nota foi registrada à mão.
    provider_ref = models.CharField("referência no emissor", max_length=60, blank=True, db_index=True)
    provider_environment = models.CharField("ambiente do emissor", max_length=20, blank=True)
    provider_status = models.CharField("situação no emissor", max_length=40, blank=True)
    provider_message = models.TextField("mensagem da SEFAZ", blank=True)
    xml_url = models.URLField("XML", max_length=500, blank=True)
    issued_at = models.DateTimeField("emitida em", null=True, blank=True)
    attempts = models.PositiveIntegerField("tentativas de emissão", default=0)
    # Só para box e ração recorrente em que a cobrança não diz o meio com segurança: a equipe confere e registra aqui.
    payment_form_override = models.CharField("meio de pagamento conferido", max_length=2, blank=True)
    payment_form_note = models.CharField("como o meio foi conferido", max_length=255, blank=True)

    class Meta:
        verbose_name = "documento fiscal"
        verbose_name_plural = "documentos fiscais"
        ordering = ["status", "-created_at"]

    def __str__(self):
        return f"{self.document_type} {self.number or '(sem número)'} · {self.get_status_display()}"

    @property
    def is_test(self) -> bool:
        """NF-e de homologação: autorizada só no ambiente de teste, sem valor fiscal."""
        return self.provider_environment == "homologacao"


class FiscalSettings(models.Model):
    """Regras fiscais da emissão automática de NF-e (uma linha só), definidas com o contador.

    Os dados cadastrais do emitente (razão social, endereço, inscrição estadual, regime e certificado A1)
    ficam no cadastro da empresa no painel do emissor; aqui vai só o que muda a cada nota.
    """

    cnpj = models.CharField("CNPJ do emitente", max_length=14, blank=True)
    state = models.CharField("UF do emitente", max_length=2, default="SP",
                             help_text="Define se a venda é dentro do estado ou para outro estado (CFOP).")
    nature_of_operation = models.CharField("natureza da operação", max_length=60, default="Venda de mercadoria")
    tax_regime = models.PositiveSmallIntegerField(
        "regime tributário", default=1, help_text="1 = Simples Nacional, 2 = Simples com excesso de sublimite, 3 = Regime Normal")
    cfop_internal = models.CharField("CFOP dentro do estado", max_length=4, default="5102")
    cfop_interstate = models.CharField("CFOP para outro estado", max_length=4, default="6108")
    icms_cst = models.CharField("CSOSN / CST do ICMS", max_length=3, default="102")
    pis_cst = models.CharField("CST do PIS", max_length=2, default="49")
    cofins_cst = models.CharField("CST da COFINS", max_length=2, default="49")
    default_origin = models.PositiveSmallIntegerField("origem padrão da mercadoria", default=0,
                                                      help_text="0 = nacional, 1/2 = estrangeira (direta/mercado interno)…")
    commercial_unit = models.CharField("unidade", max_length=6, default="UN")
    freight_mode = models.PositiveSmallIntegerField("modalidade do frete", default=0,
                                                    help_text="0 = por conta do emitente (remetente)")
    additional_info = models.TextField("informações complementares", blank=True,
                                       help_text="Texto que sai no rodapé da nota, ex.: frase do Simples Nacional.")
    auto_issue = models.BooleanField("emitir sozinho na conferência", default=False,
                                     help_text="Emite a NF-e assim que a expedição é conferida, sem clicar.")
    reviewed_with_accountant = models.BooleanField("regras conferidas com o contador", default=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = "regras da NF-e"
        verbose_name_plural = "regras da NF-e"

    def __str__(self):
        return "Regras da NF-e"

    @classmethod
    def load(cls) -> "FiscalSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class FiscalEvent(models.Model):
    """Avisos do emissor (webhook), guardados para auditoria e reprocesso."""

    document = models.ForeignKey(FiscalDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="events")
    provider = models.CharField(max_length=20, default="focusnfe")
    ref = models.CharField("referência", max_length=60, blank=True)
    status = models.CharField("situação", max_length=40, blank=True)
    payload = models.JSONField(default=dict)
    error = models.CharField(max_length=255, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "aviso do emissor"
        verbose_name_plural = "avisos do emissor"
        ordering = ["-received_at"]

    def __str__(self):
        return f"{self.ref} · {self.status}"
