from rest_framework import permissions, serializers, viewsets
from rest_framework.decorators import action, api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from apps.catalog.views import OptionalJWTAuthentication
from apps.marketing.services import attribute, promo_campaign, register_promos
from apps.orders.views import client_ip
from apps.payments.serializers import PaymentSerializer

from . import billing_change, box_change
from .models import BoxChange, Cycle, Subscription
from .services import (
    cancel_subscription,
    contract_food,
    contract_food_items,
    contract_kits,
    cutoff_for,
    pause_subscription,
    quote_food,
    resume_subscription,
)


class CycleSerializer(serializers.ModelSerializer):
    code = serializers.CharField(read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Cycle
        fields = ["id", "code", "number", "status", "status_label", "billing_date", "cutoff_date", "price_cents",
                  "shipping_cents", "paid_at", "ship_on", "expected_delivery_on"]


class BoxChangeSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    from_plan_name = serializers.CharField(source="from_plan.name", read_only=True)
    to_plan_name = serializers.CharField(source="to_plan.name", read_only=True)
    to_plan_code = serializers.CharField(source="to_plan.code", read_only=True)
    adjustment_label = serializers.CharField(source="get_adjustment_display", read_only=True)
    adjustment_payment_url = serializers.CharField(source="adjustment_payment.invoice_url", default=None, read_only=True)

    class Meta:
        model = BoxChange
        fields = ["id", "status", "status_label", "from_plan_name", "to_plan_name", "to_plan_code", "from_price_cents",
                  "to_price_cents", "effective_on", "adjustment", "adjustment_label", "adjustment_cents",
                  "adjustment_payment_url", "adjustment_paid_at", "created_at"]


class SubscriptionSerializer(serializers.ModelSerializer):
    number = serializers.CharField(read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    plan_name = serializers.CharField(source="plan.name", default=None, read_only=True)
    plan_code = serializers.CharField(source="plan.code", default=None, read_only=True)
    in_commitment = serializers.SerializerMethodField()
    box_change = serializers.SerializerMethodField()
    next_box_change_on = serializers.SerializerMethodField()
    dog_name = serializers.CharField(source="dog.name", default=None, read_only=True)
    sku_name = serializers.SerializerMethodField()
    cycles = CycleSerializer(many=True, read_only=True)
    pending_payment = serializers.SerializerMethodField()
    next_cutoff_date = serializers.SerializerMethodField()
    total_per_cycle_cents = serializers.IntegerField(read_only=True)
    pix_auto_label = serializers.SerializerMethodField()
    next_delivery_on = serializers.SerializerMethodField()
    delivery_day_available = serializers.SerializerMethodField()

    class Meta:
        model = Subscription
        fields = ["id", "number", "kind", "kind_label", "status", "status_label", "plan_name", "plan_code", "dog", "dog_name",
                  "sku_name", "quantity", "frequency_days", "commitment_months", "commitment_ends_on", "in_commitment",
                  "box_change", "next_box_change_on", "price_cents", "shipping_cents",
                  "total_per_cycle_cents", "billing_type", "shipping_address", "started_at", "next_billing_date",
                  "next_cutoff_date", "cancel_requested_at", "cancel_effective_date", "cycles", "pending_payment",
                  "pix_auto_status", "pix_auto_label", "card_last4", "card_brand", "card_refused_at", "delivery_day", "next_delivery_on", "delivery_day_available",
                  "created_at"]

    def get_next_delivery_on(self, obj):
        """Próxima entrega prevista: a do ciclo em aberto, ou a da próxima cobrança."""
        if not obj.delivery_day:
            return None
        from . import delivery_day as dd

        open_cycle = next((c for c in obj.cycles.all() if c.expected_delivery_on
                           and c.status not in ("delivered", "canceled", "shipped")), None)
        if open_cycle:
            return open_cycle.expected_delivery_on
        return dd.delivery_for_billing(obj, obj.next_billing_date) if obj.next_billing_date else None

    def get_delivery_day_available(self, obj) -> bool:
        from . import delivery_day as dd

        return dd.enabled() and dd.supports(obj.kind, obj.frequency_days) and obj.status not in ("canceled", "ended")

    def get_pix_auto_label(self, obj) -> str:
        return obj.get_pix_auto_status_display() if obj.pix_auto_status else ""

    def get_in_commitment(self, obj) -> bool:
        from .services import in_commitment

        return in_commitment(obj)

    def get_box_change(self, obj):
        """Troca aberta, diferença pendente ou troca aplicada nos últimos 45 dias (para a Minha Vila)."""
        from datetime import timedelta

        from django.utils import timezone

        change = obj.box_changes.exclude(status=BoxChange.Status.CANCELED).order_by("-created_at").first()
        if change is None:
            return None
        pending = change.adjustment == BoxChange.Adjustment.CREDIT_OFFER or (
            change.adjustment == BoxChange.Adjustment.CHARGE and change.adjustment_paid_at is None)
        recent = change.applied_at is None or timezone.now() - change.applied_at <= timedelta(days=45)
        return BoxChangeSerializer(change).data if (pending or recent) else None

    def get_next_box_change_on(self, obj):
        if obj.kind != Subscription.Kind.KIT or obj.status != Subscription.Status.ACTIVE:
            return None
        window = box_change.next_window(obj)
        return window[1] if window else None

    def get_sku_name(self, obj):
        return obj.sku.display_name if obj.sku_id else None

    def get_pending_payment(self, obj):
        # A que vence primeiro: no Pix com dia de receber, a da 1ª entrega (avulsa) vem antes da do mês seguinte.
        # Só o que já dá para pagar: a próxima mensalidade (gerada até 40 dias antes) aparece perto do vencimento.
        from datetime import date, timedelta

        from django.db.models import Q

        soon = Q(status="OVERDUE") | Q(due_date__isnull=True) | Q(due_date__lte=date.today() + timedelta(days=10))
        payment = (obj.payments.filter(status__in=["PENDING", "OVERDUE"]).filter(soon)
                   .order_by("due_date", "-created_at").first())
        if payment:
            return PaymentSerializer(payment).data
        if not obj.asaas_subscription_id and obj.status == Subscription.Status.PENDING:
            # 1º pagamento no cartão: a cobrança só existe depois que o cliente paga na página do Asaas.
            from .billing_change import open_checkout_url

            url = open_checkout_url(obj)
            if url:
                return {"id": 0, "external_id": obj.asaas_checkout_id, "purpose": "subscription",
                        "billing_type": "CREDIT_CARD", "status": "PENDING", "status_label": "Aguardando pagamento",
                        "is_paid": False, "value_cents": obj.total_per_cycle_cents, "refunded_cents": 0,
                        "due_date": None, "invoice_url": url, "bank_slip_url": "", "pix_payload": "",
                        "pix_qr_image": "", "confirmed_at": None, "reference": obj.number, "created_at": obj.created_at}
        return None

    def get_next_cutoff_date(self, obj):
        return cutoff_for(obj.next_billing_date) if obj.next_billing_date else None


class SubscriptionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SubscriptionSerializer

    def get_queryset(self):
        return (
            Subscription.objects.filter(user=self.request.user)
            .select_related("plan", "dog", "sku__product")
            .prefetch_related("cycles", "payments", "box_changes__to_plan", "box_changes__from_plan")
        )

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        sub = self.get_object()
        result = cancel_subscription(sub, actor=request.user, reason=request.data.get("reason", ""))
        sub.refresh_from_db()
        return Response({**result, "subscription": SubscriptionSerializer(sub).data})

    @action(detail=True, methods=["get"], url_path="box-options")
    def box_options(self, request, pk=None):
        return Response({"options": box_change.options_for(self.get_object())})

    @action(detail=True, methods=["post", "delete"], url_path="box-change")
    def box_change(self, request, pk=None):
        sub = self.get_object()
        if request.method == "DELETE":
            box_change.cancel_change(sub, actor=request.user)
            message = "Pedido de troca desfeito. Seu box atual continua."
        else:
            change = box_change.request_change(sub, request.data.get("plan", ""), actor=request.user)
            message = (f"Troca para o {change.to_plan.name} agendada. Vale a partir da cobrança de "
                       f"{change.effective_on:%d/%m/%Y}, sem reiniciar o seu período contratado.")
        sub.refresh_from_db()
        return Response({"message": message, "subscription": SubscriptionSerializer(sub).data})

    @action(detail=True, methods=["post"], url_path="box-change/settle")
    def settle_box_change(self, request, pk=None):
        sub = self.get_object()
        change = sub.box_changes.filter(adjustment=BoxChange.Adjustment.CREDIT_OFFER).first()
        if change is None:
            return Response({"detail": "Não há diferença a devolver."}, status=400)
        result = box_change.settle_credit(change, actor=request.user, choice=request.data.get("choice", ""))
        sub.refresh_from_db()
        return Response({**result, "subscription": SubscriptionSerializer(sub).data})

    @action(detail=True, methods=["get", "post"], url_path="delivery-day")
    def delivery_day(self, request, pk=None):
        """Dia de receber: GET mostra os dias com a próxima entrega de cada um; POST troca o dia."""
        from . import delivery_day as dd

        sub = self.get_object()
        if request.method == "GET":
            return Response(dd.change_options(sub))
        result = dd.change_day(sub, request.data.get("day"), actor=request.user)
        sub.refresh_from_db()
        return Response({**result, "subscription": SubscriptionSerializer(sub).data})

    @action(detail=True, methods=["post"])
    def billing(self, request, pk=None):
        """Pagar ou trocar o cartão (pela página do Asaas, devolve checkout_url) ou mudar para Pix."""
        sub = self.get_object()
        target = request.data.get("billing_type", "")
        if target == Subscription.BillingType.PIX:
            result = billing_change.change_to_pix(sub, actor=request.user)
        elif target == Subscription.BillingType.CREDIT_CARD:
            result = billing_change.pay_with_card(sub, actor=request.user)
        else:
            return Response({"detail": "Escolha cartão de crédito ou Pix."}, status=400)
        sub.refresh_from_db()
        return Response({**result, "subscription": SubscriptionSerializer(sub).data})

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        sub = self.get_object()
        result = pause_subscription(sub, actor=request.user, reason=request.data.get("reason", ""))
        sub.refresh_from_db()
        return Response({**result, "subscription": SubscriptionSerializer(sub).data})

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        sub = self.get_object()
        result = resume_subscription(sub, actor=request.user)
        sub.refresh_from_db()
        return Response({**result, "subscription": SubscriptionSerializer(sub).data})


@api_view(["POST"])
def contract_kit_view(request):
    campaign = promo_campaign(request, request.user)
    subs = contract_kits(
        request.user,
        plan_code=request.data.get("plan", ""),
        dog_ids=[int(x) for x in request.data.get("dog_ids") or []],
        address_id=request.data.get("address_id"),
        billing_type=request.data.get("billing_type", ""),
        commitment_months=request.data.get("commitment_months"),
        offer_id=int(request.data.get("offer_id") or 0),
        accept_terms=bool(request.data.get("accept_terms")),
        checkout_key=request.headers.get("Idempotency-Key") or request.data.get("idempotency_key", ""),
        ip=client_ip(request),
        food=request.data.get("food") or None,
        discount_bp=campaign.subscription_discount_bp if campaign else 0,
        delivery_day=request.data.get("delivery_day"),
        coupon_code=request.data.get("coupon_code") or "",
    )
    if campaign is not None:
        register_promos(subs, campaign)
    attribute(request, "subscription", user=request.user, subscriptions=subs)
    return Response({"subscriptions": SubscriptionSerializer(subs, many=True).data}, status=201)


@api_view(["POST"])
@authentication_classes([OptionalJWTAuthentication])
@permission_classes([permissions.AllowAny])
def club_coupon_view(request):
    """Confere um cupom na assinatura do Club antes de fechar: {plan, commitment_months, code}."""
    from apps.backoffice.coupons import evaluate_club
    from apps.plans.models import Plan

    plan = Plan.objects.filter(code=request.data.get("plan") or "", is_active=True).first()
    offer = plan.current_offer() if plan else None
    if offer is None or not offer.price_cents:
        return Response({"detail": "Plano não encontrado."}, status=400)
    try:
        months = int(request.data.get("commitment_months") or 0) or None
    except (TypeError, ValueError):
        months = None
    full = offer.price_for(months)
    code = request.data.get("code") or ""
    if not code.strip():
        return Response({"coupon": None})
    user = request.user if request.user.is_authenticated else None
    if user is not None and promo_campaign(request, user) is not None:
        return Response({"coupon": {"code": code.strip().upper(), "valid": False, "discount_cents": 0,
                                    "error": "Você já tem o desconto da campanha na mensalidade; o cupom não vale junto."}})
    result = evaluate_club(code, user, price_cents=full, shipping_cents=offer.shipping_cents)
    return Response({"coupon": result.as_dict(full)})


@api_view(["POST"])
def contract_food_view(request):
    if request.data.get("items") is not None:
        subs = contract_food_items(
            request.user, items=request.data.get("items"), address_id=request.data.get("address_id"),
            billing_type=request.data.get("billing_type", ""),
            expected_total_cents=int(request.data.get("expected_total_cents") or -1),
            accept_terms=bool(request.data.get("accept_terms")),
            checkout_key=request.headers.get("Idempotency-Key") or request.data.get("idempotency_key", ""),
            ip=client_ip(request), delivery_day=request.data.get("delivery_day"),
        )
        attribute(request, "subscription", user=request.user, subscriptions=subs)
        return Response({"subscriptions": SubscriptionSerializer(subs, many=True).data}, status=201)
    sub = contract_food(
        request.user,
        sku_id=int(request.data.get("sku_id") or 0),
        quantity=int(request.data.get("quantity") or 1),
        frequency_days=int(request.data.get("frequency_days") or 30),
        address_id=request.data.get("address_id"),
        billing_type=request.data.get("billing_type", ""),
        dog_id=request.data.get("dog_id"),
        expected_price_cents=int(request.data.get("expected_price_cents") or -1),
        accept_terms=bool(request.data.get("accept_terms")),
        checkout_key=request.headers.get("Idempotency-Key") or request.data.get("idempotency_key", ""),
        ip=client_ip(request), delivery_day=request.data.get("delivery_day"),
    )
    attribute(request, "subscription", user=request.user, subscriptions=[sub])
    return Response({"subscriptions": [SubscriptionSerializer(sub).data]}, status=201)


@api_view(["POST"])
@authentication_classes([OptionalJWTAuthentication])
@permission_classes([permissions.AllowAny])
def quote_food_view(request):
    """Ração marcada como "receber todo mês" no carrinho: preço por entrega com o desconto de recorrência."""
    return Response(quote_food(request.user, request.data.get("items") or [], request.data.get("cep")))


@api_view(["POST"])
@authentication_classes([OptionalJWTAuthentication])
@permission_classes([permissions.AllowAny])
def delivery_days_view(request):
    """Dias de receber para o checkout, com a primeira entrega prevista de cada um para o CEP.

    Corpo: {kind: "kit"|"food", cep, plan (kit), items (ração: [{sku_id, quantity, frequency_days}])}.
    """
    from apps.catalog.models import SKU
    from apps.plans.models import Plan

    from . import delivery_day as dd

    kind = request.data.get("kind") or "kit"
    cep = request.data.get("cep") or ""
    if kind == "kit":
        plan = Plan.objects.filter(code=request.data.get("plan") or "").first()
        transit = dd.transit_days(cep, plan=plan) if plan else dd.reserve_transit_days()
        return Response(dd.options(Subscription.Kind.KIT, transit))
    rows = [r for r in (request.data.get("items") or []) if isinstance(r, dict)]
    monthly = [r for r in rows if dd.supports(Subscription.Kind.FOOD, r.get("frequency_days") or 30)]
    if not monthly:
        return Response({"enabled": False, "days": [], "transit_days": None, "recommended": None,
                         "reason": "Ração quinzenal não tem dia do mês: chega a cada 14 dias a partir da primeira."})
    skus = {s.pk: s for s in SKU.objects.filter(pk__in=[int(r.get("sku_id") or 0) for r in monthly])}
    items = [(skus[int(r["sku_id"])], int(r.get("quantity") or 1), skus[int(r["sku_id"])].price_cents or 0)
             for r in monthly if int(r.get("sku_id") or 0) in skus]
    transit = dd.transit_days(cep, items=items) if items else dd.reserve_transit_days()
    freq = 60 if all(int(r.get("frequency_days") or 30) == 60 for r in monthly) else 30
    data = dd.options(Subscription.Kind.FOOD, transit, frequency_days=freq,
                      first_extra=dd.first_extra_days([sku for sku, _, _ in items]))
    data["partial"] = len(monthly) < len(rows)
    return Response(data)


@api_view(["POST"])
@authentication_classes([OptionalJWTAuthentication])
@permission_classes([permissions.AllowAny])
def subscription_shipping_view(request):
    """Frete e prazo no checkout da assinatura: {plan, cep, food?: {sku_id, quantity}}.

    O box é grátis e devolve a cotação para aparecer riscada; a ração devolve o frete que será cobrado.
    """
    from apps.catalog.models import SKU
    from apps.orders.delivery import cep_digits
    from apps.plans.models import Plan

    from .box_shipping import box_shipping, food_shipping

    plan = Plan.objects.filter(code=request.data.get("plan") or "", is_active=True).first()
    cep = cep_digits(str(request.data.get("cep") or ""))
    if plan is None or len(cep) != 8:
        return Response({"detail": "Informe o plano e o CEP."}, status=400)
    food = request.data.get("food")
    food_data = None
    if isinstance(food, dict):
        try:
            sku_id, quantity = int(food.get("sku_id") or 0), int(food.get("quantity") or 1)
        except (TypeError, ValueError):
            sku_id, quantity = 0, 0
        sku = SKU.objects.select_related("product").filter(pk=sku_id, is_active=True,
                                                           product__is_recurring_food=True).first()
        # Ração que saiu do ar não derruba o frete do box: volta sem o bloco dela.
        if sku is not None and sku.price_cents and 1 <= quantity <= 10:
            food_data = food_shipping(cep, sku, quantity)
    return Response({"box": box_shipping(cep, plan), "food": food_data})


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def club_status_view(request):
    """Estado público do Club para os CTAs da loja: pré-lançamento, aberto ou lista de espera. Sem números."""
    from . import admission

    response = Response(admission.public_state())
    response["Cache-Control"] = "no-store"
    return response
