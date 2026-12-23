"""Medição própria do site (22/12/2026): visitas, passos do funil e carrinhos.

O visitante é o mesmo id aleatório do navegador usado nas campanhas (`pv.vid`): sem cookie de terceiros. Não guardamos
IP nem parâmetros da URL. A conta só é ligada à visita quando a pessoa entra ou se identifica no checkout.
Nada aqui participa da compra: se esta parte falhar, a loja segue igual.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class Visit(models.Model):
    """Uma visita: termina depois de 30 minutos sem atividade (regra aplicada no navegador)."""

    visitor = models.CharField("visitante", max_length=40, db_index=True)
    session = models.CharField("sessão", max_length=40, unique=True)
    started_at = models.DateTimeField("início", db_index=True)
    source = models.CharField("origem", max_length=60, default="Direto")
    campaign = models.CharField("campanha (utm)", max_length=80, blank=True)
    landing = models.CharField("página de chegada", max_length=200, blank=True)
    device = models.CharField("aparelho", max_length=20, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+", verbose_name="cliente")
    internal = models.BooleanField("equipe", default=False, help_text="Navegador da equipe: fica fora dos números.")

    class Meta:
        verbose_name = "visita"
        verbose_name_plural = "visitas"
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.source} · {self.started_at:%d/%m %H:%M}"


class VisitEvent(models.Model):
    class Kind(models.TextChoices):
        PAGE = "page", "Página"
        PRODUCT = "product", "Viu um produto"
        CART = "cart", "Pôs no carrinho"
        CHECKOUT = "checkout", "Abriu o checkout"
        ORDER = "order", "Fez pedido"
        CLUB = "club", "Viu o Club"
        SUBSCRIBE = "subscribe", "Abriu a assinatura"
        SUBSCRIBED = "subscribed", "Assinou"

    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="events", verbose_name="visita")
    kind = models.CharField("tipo", max_length=12, choices=Kind.choices)
    path = models.CharField("página", max_length=200, blank=True)
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                verbose_name="produto")
    order = models.ForeignKey("orders.Order", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    subscription = models.ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+")
    created_at = models.DateTimeField("quando", db_index=True)

    class Meta:
        verbose_name = "passo da visita"
        verbose_name_plural = "passos da visita"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["order"], condition=Q(order__isnull=False), name="visit_event_one_per_order"),
            models.UniqueConstraint(fields=["subscription"], condition=Q(subscription__isnull=False),
                                    name="visit_event_one_per_subscription"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.path}"


class VisitorCart(models.Model):
    """Retrato do carrinho do navegador. O carrinho de verdade continua no navegador; o valor é calculado na consulta."""

    class Status(models.TextChoices):
        OPEN = "open", "Com itens"
        EMPTIED = "emptied", "Esvaziado"
        ORDERED = "ordered", "Virou pedido"

    visitor = models.CharField("visitante", max_length=40, db_index=True)
    status = models.CharField("situação", max_length=10, choices=Status.choices, default=Status.OPEN)
    items = models.JSONField("itens", default=list, help_text="[{sku_id, quantity, recurring}]")
    created_at = models.DateTimeField("começou em")
    active_at = models.DateTimeField("última atividade", db_index=True)
    checkout_at = models.DateTimeField("abriu o checkout em", null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+", verbose_name="cliente")
    internal = models.BooleanField("equipe", default=False)

    class Meta:
        verbose_name = "carrinho do visitante"
        verbose_name_plural = "carrinhos dos visitantes"
        ordering = ["-active_at"]
        constraints = [
            models.UniqueConstraint(fields=["visitor"], condition=Q(status="open"), name="visitor_cart_one_open"),
        ]

    def __str__(self):
        return f"{self.get_status_display()} · {len(self.items)} item(ns)"
