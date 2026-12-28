"""API do painel de gestão (/admin no site). Tudo exige papel da equipe; as regras de negócio ficam nos serviços."""

from __future__ import annotations

from django.db import transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, parsers, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from apps.catalog import member_pricing
from apps.catalog.models import SKU, Product, Tag, category_options
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, has_role, low_stock_threshold, require_role
from apps.catalog.store_tree import FOOD_SECTIONS
from apps.inventory.models import StockLevel

from . import board_cleanup, catalog, costs, finance, purge
from .models import Campaign, CostItem, CostItemChange, Coupon, ProjectionScenario
from .serializers import (AdminProductSerializer, AdminSKUSerializer, CampaignSerializer, CostItemChangeSerializer,
                          CostItemSerializer,
                          CouponSerializer, ScenarioSerializer)

ALL_STAFF = Roles.ALL
FINANCE = (Roles.GESTOR, Roles.FINANCEIRO)
CATALOG_EDIT = (Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR)
OPS = (Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR, Roles.ATENDIMENTO)
MARKETING_VIEW = (Roles.GESTOR, Roles.FINANCEIRO, Roles.ATENDIMENTO)


def staff_roles(user) -> list[str]:
    if user.is_superuser:
        return list(Roles.ALL)
    return sorted(set(user.groups.filter(name__in=Roles.ALL).values_list("name", flat=True)))


class RoleViewSetMixin:
    """read_roles para GET; write_roles para o resto."""

    read_roles: tuple = ALL_STAFF
    write_roles: tuple = (Roles.GESTOR,)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        roles = self.read_roles if request.method in ("GET", "HEAD", "OPTIONS") else self.write_roles
        require_role(request.user, *roles)


# ---------------------------------------------------------------- sessão e números


@api_view(["GET"])
def me(request):
    roles = staff_roles(request.user)
    if not roles:
        require_role(request.user, *Roles.ALL)
    return Response({"id": request.user.pk, "name": request.user.full_name or request.user.email,
                     "email": request.user.email, "roles": roles, "is_superuser": request.user.is_superuser,
                     "can": {
                         "finance": has_role(request.user, *FINANCE),
                         "catalog_edit": has_role(request.user, *CATALOG_EDIT),
                         "plans_edit": has_role(request.user, Roles.GESTOR),
                         "products_purge": has_role(request.user, Roles.GESTOR),
                         "test_purge": has_role(request.user, Roles.GESTOR),
                         "marketing_edit": has_role(request.user, Roles.GESTOR),
                         "marketing_view": has_role(request.user, *MARKETING_VIEW),
                         "operations": has_role(request.user, Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR),
                         "team_manage": request.user.is_superuser,
                         "payments_view": has_role(request.user, Roles.GESTOR, Roles.FINANCEIRO, Roles.ATENDIMENTO),
                         "subscriptions_manage": has_role(request.user, Roles.GESTOR, Roles.ATENDIMENTO),
                         "customers_view": has_role(request.user, Roles.GESTOR, Roles.ATENDIMENTO, Roles.FINANCEIRO,
                                                    Roles.OPERACAO, Roles.CURADOR),
                         "support_view": has_role(request.user, Roles.GESTOR, Roles.ATENDIMENTO, Roles.FINANCEIRO),
                         "reviews_view": has_role(request.user, Roles.GESTOR, Roles.ATENDIMENTO, Roles.CURADOR),
                         "stock_view": has_role(request.user, Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR, Roles.FINANCEIRO),
                         "incidents_view": has_role(request.user, Roles.GESTOR, Roles.OPERACAO, Roles.ATENDIMENTO),
                         "label_print": has_role(request.user, Roles.GESTOR, Roles.OPERACAO),
                         "packages_view": has_role(request.user, Roles.GESTOR, Roles.OPERACAO, Roles.FINANCEIRO),
                         "emails_view": has_role(request.user, Roles.GESTOR, Roles.ATENDIMENTO, Roles.FINANCEIRO, Roles.OPERACAO),
                         "emails_edit": has_role(request.user, Roles.GESTOR),
                         # Compras via NF-e e Central de Custos
                         "purchasing_view": has_role(request.user, Roles.GESTOR, Roles.FINANCEIRO, Roles.OPERACAO,
                                                     Roles.CURADOR),
                         "purchasing_import": has_role(request.user, Roles.GESTOR, Roles.FINANCEIRO),
                         "purchasing_receive": has_role(request.user, Roles.GESTOR, Roles.OPERACAO),
                         "costs_central": has_role(request.user, Roles.GESTOR, Roles.FINANCEIRO),
                         "payables": has_role(request.user, Roles.GESTOR, Roles.FINANCEIRO),
                         # Rações sob demanda (Produtos › Rações)
                         "food_view": has_role(request.user, *ALL_STAFF),
                     }})


@api_view(["GET"])
def dashboard(request):
    require_role(request.user, *ALL_STAFF)
    months = max(3, min(24, int(request.query_params.get("months") or 12)))
    data = finance.dashboard(months)
    if not has_role(request.user, *FINANCE):
        # Margem e resultado só para gestor e financeiro.
        for key in ("contribution_month_cents", "contribution_margin_month", "result_month_cents"):
            data["kpis"][key] = None
    return Response(data)


@api_view(["GET"])
def finance_result(request):
    require_role(request.user, *FINANCE)
    return Response(finance.month_result(finance.parse_month(request.query_params.get("month"))))


@api_view(["GET"])
def finance_series(request):
    require_role(request.user, *FINANCE)
    months = max(3, min(24, int(request.query_params.get("months") or 12)))
    return Response(finance.results_series(finance.last_months(months)))


@api_view(["GET"])
def plan_economics(request):
    require_role(request.user, Roles.GESTOR, Roles.FINANCEIRO, Roles.CURADOR)
    return Response(finance.plan_economics())


@api_view(["GET", "POST"])
def pricing_plans(request):
    """Precificação de assinaturas: resumo dos boxes (GET) e meta de margem (POST target_margin_bp)."""
    from apps.core.models import OperationalSetting

    from . import plan_pricing

    require_role(request.user, *FINANCE)
    if request.method == "POST" and "target_margin_bp" in (request.data or {}):
        try:
            target = int(request.data.get("target_margin_bp"))
        except (TypeError, ValueError) as exc:
            raise DomainError("Meta de margem inválida.") from exc
        if not 0 <= target < 10000:
            raise DomainError("A meta de margem precisa ficar entre 0% e 99,99%.")
        before = plan_pricing.target_margin_bp()
        OperationalSetting.objects.update_or_create(
            key="plan_margin_target_bp",
            defaults={"value": target, "description": "Meta de margem após custos variáveis dos boxes (bp)."})
        audit(request.user, "plan_margin_target_changed", OperationalSetting.objects.get(key="plan_margin_target_bp"),
              reason=str(request.data.get("reason", ""))[:500], changes={"de": before, "para": target})
    if request.method == "POST" and any(k in (request.data or {}) for k in ("advantage_default", "advantage_plans")):
        from . import box_advantage

        payload = {"reason": request.data.get("reason", "")}
        if "advantage_default" in request.data:
            payload["default"] = request.data["advantage_default"]
        if "advantage_plans" in request.data:
            payload["plans"] = request.data["advantage_plans"]
        box_advantage.save_bands(payload, request.user)
    from . import box_advantage, box_price_rule

    if request.method == "POST" and "price_rule" in (request.data or {}):
        rule = request.data.get("price_rule")
        if not isinstance(rule, dict):
            raise DomainError("Envie a regra de preço.")
        box_price_rule.save({**rule, "reason": request.data.get("reason", "")}, request.user)
    return Response({"target_margin_bp": plan_pricing.target_margin_bp(), "plans": plan_pricing.overview(),
                     "advantage_bands": box_advantage.bands_config(), "price_rule": box_price_rule.config()})


@api_view(["POST"])
def pricing_plan_detail(request, pk: int):
    """Simula a precificação de um box com os parâmetros da tela. Nada é salvo."""
    from apps.plans.models import Plan

    from . import plan_pricing

    require_role(request.user, *FINANCE)
    plan = get_object_or_404(Plan, pk=pk)
    return Response(plan_pricing.plan_pricing(plan, request.data or {}))


@api_view(["GET"])
def pricing_plan_month(request, pk: int):
    """Rentabilidade consolidada do box no mês (?month=AAAA-MM): kits fechados no mês, um a um e somados.
    Sem kits, simulação com ?boxes=N (padrão 30) da composição atual. Nada é salvo."""
    from apps.plans.models import Plan

    from . import box_composition
    from .finance import parse_month

    require_role(request.user, *FINANCE)
    plan = get_object_or_404(Plan, pk=pk)
    try:
        boxes = int(request.query_params.get("boxes") or 30)
    except ValueError as exc:
        raise DomainError("Quantidade de boxes inválida.") from exc
    return Response(box_composition.plan_month(plan, parse_month(request.query_params.get("month")),
                                               simulate_boxes=min(max(boxes, 1), 10000)))


@api_view(["GET", "POST"])
def pricing_products(request):
    """Precificação de produtos: lista com margens (GET, filtros) e metas da loja e das categorias (POST)."""
    from . import product_pricing

    require_role(request.user, *FINANCE)
    if request.method == "POST":
        product_pricing.save_targets(request.data or {}, request.user)
    return Response(product_pricing.list_rows(request.query_params))


@api_view(["POST"])
def pricing_product_simulate(request, pk: int):
    """Simula novos preços de um SKU. Nada é salvo."""
    from apps.catalog.models import SKU

    from . import product_pricing

    require_role(request.user, *FINANCE)
    sku = get_object_or_404(SKU.objects.select_related("product__category"), pk=pk)
    return Response(product_pricing.simulate(sku, request.data or {}))


@api_view(["GET", "POST"])
def member_discount_rule(request):
    """Desconto fixo de membro: prévia (GET ?bp=&include_manual=) e gravação (POST, gestor)."""
    from . import member_discount

    require_role(request.user, *FINANCE)
    changed = member_discount.save(request.data or {}, request.user) if request.method == "POST" else None
    return Response({**member_discount.preview(request.query_params, request.user), "changed": changed})


@api_view(["GET", "POST"])
def price_proposals(request):
    """Propostas de preço: lista (GET ?status=&sku=) e criação (POST, gestor ou financeiro)."""
    from apps.catalog.models import SKU

    from . import product_pricing
    from .models import PriceProposal

    require_role(request.user, *FINANCE)
    if request.method == "POST":
        sku = get_object_or_404(SKU.objects.select_related("product__category"), pk=request.data.get("sku"))
        p = product_pricing.create_proposal(sku, request.data, request.user)
        return Response(product_pricing.proposal_dict(p), status=201)
    qs = PriceProposal.objects.select_related("sku__product", "created_by", "decided_by", "published_by")
    if request.query_params.get("status"):
        qs = qs.filter(status__in=request.query_params["status"].split(","))
    if request.query_params.get("sku"):
        qs = qs.filter(sku_id=request.query_params["sku"])
    return Response([product_pricing.proposal_dict(p) for p in qs[:200]])


@api_view(["POST"])
def price_proposals_bulk(request):
    """Aprovar, publicar ou aprovar e publicar várias propostas de uma vez (só o gestor aprova e publica)."""
    from apps.core.services import Roles

    from . import product_pricing

    require_role(request.user, Roles.GESTOR)
    verbs = {"approve": ["approve"], "publish": ["publish"], "approve_publish": ["approve", "publish"]}.get(
        str(request.data.get("action") or ""))
    if not verbs:
        raise DomainError("Ação em lote desconhecida.")
    try:
        ids = [int(x) for x in request.data.get("ids") or []]
    except (TypeError, ValueError) as exc:
        raise DomainError("Lista de propostas inválida.") from exc
    if not ids:
        raise DomainError("Selecione ao menos uma proposta.")
    return Response(product_pricing.act_many(ids, verbs, request.user, request.data.get("note", "")))


@api_view(["POST"])
def price_proposal_action(request, pk: int, verb: str):
    from . import product_pricing
    from .models import PriceProposal

    require_role(request.user, *FINANCE)
    p = get_object_or_404(PriceProposal, pk=pk)
    p = product_pricing.act(p, verb, request.user, request.data.get("note", ""))
    return Response(product_pricing.proposal_dict(p))


@api_view(["GET"])
def projection_defaults(request):
    require_role(request.user, *FINANCE)
    return Response(finance.projection_defaults())


@api_view(["GET"])
def finance_overview(request):
    """Visão geral do Financeiro: realizado, projetado (separados), alertas e pendências."""
    from . import fin_overview

    require_role(request.user, *FINANCE)
    return Response(fin_overview.overview())


@api_view(["GET"])
def finance_price_history(request):
    """Histórico de preços, ofertas, propostas e metas (da auditoria)."""
    from . import fin_overview

    require_role(request.user, *FINANCE)
    return Response(fin_overview.price_history(request.query_params))


@api_view(["POST"])
def projection_run(request):
    """Simulador: roda a projeção no servidor. {inputs, sensitivity?, compare?: [{name, inputs}]}. Nada é salvo."""
    from . import simulator

    require_role(request.user, *FINANCE)
    return Response(simulator.simulate(request.data or {}))


@api_view(["GET"])
def lookups(request):
    require_role(request.user, *ALL_STAFF)
    from apps.plans.models import Plan

    return Response({
        # Categoria única (14/12/2026): uma lista só, em ordem de árvore (Departamento › Subcategoria).
        "categories": category_options(),
        "plans": [{"id": p.pk, "code": p.code, "name": p.name} for p in Plan.objects.order_by("sort")],
        "cost_categories": [{"value": v, "label": label} for v, label in CostItem.Category.choices],
        "cost_kinds": [{"value": v, "label": label} for v, label in CostItem.Kind.choices],
        "cost_operations": [{"value": v, "label": label} for v, label in CostItem.Operation.choices],
        "cost_formats": [{"value": v, "label": label} for v, label in CostItem.ValueFormat.choices],
        "cost_allocations": [{"value": v, "label": label} for v, label in CostItem.Allocation.choices],
        "cost_payment_methods": [{"value": v, "label": label} for v, label in CostItem.PaymentMethod.choices],
        "campaign_channels": [{"value": v, "label": label} for v, label in Campaign.Channel.choices],
        "campaign_statuses": [{"value": v, "label": label} for v, label in Campaign.Status.choices],
        "coupon_kinds": [{"value": v, "label": label} for v, label in Coupon.Kind.choices],
        # Configurações › Estoque baixo: a lista de Produtos e o Resumo usam o mesmo número.
        "low_stock_threshold": low_stock_threshold(),
        # Ingredientes, materiais e características para a "Indicação para o box" do SKU.
        "sku_tags": [{"code": t.code, "name": t.name, "kind": t.kind, "kind_label": t.get_kind_display()}
                     for t in Tag.objects.exclude(kind="health").order_by("kind", "name")],
        # Desconto fixo de membro (None = desligado): SKU novo já nasce com o preço de membro calculado.
        "member_discount_bp": member_pricing.load_rule().bp,
    })


# ---------------------------------------------------------------- cadastros simples


class CostItemViewSet(RoleViewSetMixin, viewsets.ModelViewSet):
    """Estrutura de custos: cadastro, histórico, novo valor com vigência e custos iniciais sugeridos."""

    serializer_class = CostItemSerializer
    read_roles = FINANCE
    write_roles = FINANCE
    queryset = CostItem.objects.select_related("plan", "previous")

    def perform_create(self, serializer):
        reason = serializer.validated_data.get("change_reason", "")
        costs.log_create(self.request.user, serializer.save(), reason=reason)

    def perform_update(self, serializer):
        before = serializer.instance.snapshot()
        reason = serializer.validated_data.get("change_reason", "")
        costs.log_update(self.request.user, serializer.save(), before, reason=reason)

    def perform_destroy(self, instance):
        costs.log_delete(self.request.user, instance, reason=self.request.query_params.get("reason", ""))
        instance.delete()

    @action(detail=True, methods=["post"], url_path="new-value")
    def new_value(self, request, pk=None):
        from datetime import date as _date

        item = self.get_object()
        try:
            starts_on = _date.fromisoformat(str(request.data.get("starts_on")))
        except ValueError as exc:
            raise DomainError("Informe a data a partir da qual vale o novo valor.") from exc

        def opt_int(key):
            value = request.data.get(key)
            if value in (None, ""):
                return None
            try:
                return max(0, int(value))
            except (TypeError, ValueError) as exc:
                raise DomainError("Valor inválido.") from exc

        new = costs.new_value(request.user, item, starts_on=starts_on, amount_cents=opt_int("amount_cents"),
                              rate_bp=opt_int("rate_bp"), reason=str(request.data.get("reason", "")))
        return Response(CostItemSerializer(new).data, status=201)

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        item = self.get_object()
        ids = {item.pk}
        # a cadeia de valores (anteriores e seguintes) conta como o mesmo custo
        prev = item.previous
        while prev is not None and prev.pk not in ids:
            ids.add(prev.pk)
            prev = prev.previous
        nxt = list(CostItem.objects.filter(previous_id__in=ids).values_list("pk", flat=True))
        while nxt:
            new_ids = [i for i in nxt if i not in ids]
            ids.update(new_ids)
            nxt = list(CostItem.objects.filter(previous_id__in=new_ids).values_list("pk", flat=True)) if new_ids else []
        rows = CostItemChange.objects.filter(cost_item_id__in=ids).select_related("actor")
        return Response(CostItemChangeSerializer(rows, many=True).data)

    @action(detail=False, methods=["get"])
    def changes(self, request):
        rows = CostItemChange.objects.select_related("actor")[:300]
        return Response(CostItemChangeSerializer(rows, many=True).data)

    @action(detail=False, methods=["get", "post"])
    def defaults(self, request):
        if request.method == "GET":
            return Response({"items": costs.defaults_preview()})
        from datetime import date as _date

        try:
            starts_on = _date.fromisoformat(str(request.data.get("starts_on") or timezone.localdate().replace(day=1)))
        except ValueError as exc:
            raise DomainError("Data de início inválida.") from exc
        keys = request.data.get("keys") or []
        if not isinstance(keys, list):
            raise DomainError("Lista de custos inválida.")
        created = costs.create_defaults(request.user, [str(k) for k in keys], starts_on)
        return Response(CostItemSerializer(created, many=True).data, status=201)


class CampaignViewSet(RoleViewSetMixin, viewsets.ModelViewSet):
    serializer_class = CampaignSerializer
    read_roles = MARKETING_VIEW
    write_roles = (Roles.GESTOR,)
    queryset = Campaign.objects.select_related("lead_coupon").prefetch_related("coupons")

    def perform_destroy(self, instance):
        if instance.leads.exists() or instance.conversions.exists():
            raise DomainError("Campanha com leads ou vendas registradas não pode ser excluída. Encerre a campanha.")
        if (instance.coupons.filter(orders__isnull=False).exists()
                or instance.coupons.filter(subscription_promos__isnull=False).exists()):
            raise DomainError("Campanha com cupom já usado em pedido não pode ser excluída. Encerre a campanha.")
        instance.coupons.update(campaign=None)
        instance.delete()


class CouponViewSet(RoleViewSetMixin, viewsets.ModelViewSet):
    serializer_class = CouponSerializer
    read_roles = MARKETING_VIEW
    write_roles = (Roles.GESTOR,)
    queryset = Coupon.objects.select_related("campaign")

    def perform_create(self, serializer):
        audit(self.request.user, "coupon_created", serializer.save())

    def perform_update(self, serializer):
        audit(self.request.user, "coupon_changed", serializer.save(), changes=self.request.data)

    def perform_destroy(self, instance):
        if instance.orders.exists() or instance.subscription_promos.exists():
            raise DomainError("Cupom já usado em pedido ou assinatura não pode ser excluído. Desative-o.")
        instance.delete()


class ScenarioViewSet(RoleViewSetMixin, viewsets.ModelViewSet):
    serializer_class = ScenarioSerializer
    read_roles = FINANCE
    write_roles = FINANCE
    queryset = ProjectionScenario.objects.select_related("created_by")

    @staticmethod
    def _only_one_in_overview(scenario):
        # Só um cenário alimenta a Visão geral: marcar um desmarca os outros.
        if scenario.use_in_overview:
            ProjectionScenario.objects.exclude(pk=scenario.pk).filter(use_in_overview=True).update(use_in_overview=False)

    def perform_create(self, serializer):
        self._only_one_in_overview(serializer.save(created_by=self.request.user))

    def perform_update(self, serializer):
        self._only_one_in_overview(serializer.save())


# ---------------------------------------------------------------- catálogo


class ProductAdminViewSet(RoleViewSetMixin, viewsets.ModelViewSet):
    serializer_class = AdminProductSerializer
    read_roles = ALL_STAFF
    write_roles = CATALOG_EDIT
    parser_classes = [parsers.JSONParser, parsers.MultiPartParser, parsers.FormParser]

    def get_queryset(self):
        qs = (Product.objects.select_related("category__parent")
              .prefetch_related(Prefetch("skus", queryset=SKU.objects.select_related("stock", "product")
                                       .prefetch_related("contains")), "images",
                                "extra_categories")
              .order_by("name"))
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(skus__code__icontains=q)).distinct()
        return qs

    def perform_create(self, serializer):
        product = serializer.save()
        # Ração nova já nasce podendo virar pedido recorrente (dá para desmarcar depois no cadastro).
        if not product.is_recurring_food and product.category.slug in FOOD_SECTIONS:
            product.is_recurring_food = True
            product.save(update_fields=["is_recurring_food", "updated_at"])
        audit(self.request.user, "product_created", product)

    def perform_update(self, serializer):
        audit(self.request.user, "product_changed", serializer.save())

    def _fresh(self, pk):
        return Response(AdminProductSerializer(self.get_queryset().get(pk=pk), context={"request": self.request}).data)

    @action(detail=True, methods=["post"], url_path="images", parser_classes=[parsers.MultiPartParser, parsers.FormParser])
    def add_images(self, request, pk=None):
        """Envia uma ou mais fotos (campo `images` ou `image`). Até MAX_PRODUCT_IMAGES por produto."""
        require_role(request.user, *CATALOG_EDIT)
        product = self.get_object()
        files = request.FILES.getlist("images") or request.FILES.getlist("image")
        if not files:
            raise DomainError("Escolha pelo menos uma foto.")
        catalog.add_product_images(product, files, request.user)
        return self._fresh(product.pk)

    @action(detail=True, methods=["delete"], url_path=r"images/(?P<image_id>\d+)")
    def remove_image(self, request, pk=None, image_id=None):
        require_role(request.user, *CATALOG_EDIT)
        product = self.get_object()
        catalog.remove_product_image(product, int(image_id), request.user)
        return self._fresh(product.pk)

    @action(detail=True, methods=["post"], url_path="images/order")
    def order_images(self, request, pk=None):
        """Nova ordem das fotos: {"ids": [...]}; a primeira vira a principal."""
        require_role(request.user, *CATALOG_EDIT)
        product = self.get_object()
        catalog.reorder_product_images(product, request.data.get("ids") or [], request.user)
        return self._fresh(product.pk)

    def _purge_targets(self, raw):
        if isinstance(raw, str):
            raw = [x for x in raw.split(",") if x.strip()]
        try:
            ids = sorted({int(x) for x in raw or []})
        except (TypeError, ValueError):
            raise DomainError("Lista de produtos inválida.")
        products = list(Product.objects.filter(pk__in=ids).prefetch_related("skus"))
        if not ids or len(products) != len(ids):
            raise DomainError("Escolha produtos que existam.")
        return products

    @action(detail=False, methods=["get"], url_path="purge-preview")
    def purge_preview(self, request):
        """Prévia da exclusão definitiva: ?ids=1,2,3 (produtos arquivados). Só gestor."""
        require_role(request.user, Roles.GESTOR)
        return Response(purge.preview(self._purge_targets(request.query_params.get("ids", ""))))

    @action(detail=False, methods=["post"], url_path="purge")
    def purge(self, request):
        """Exclusão definitiva de produtos de teste arquivados: {"ids": [...], "confirm": "EXCLUIR"}. Só gestor."""
        require_role(request.user, Roles.GESTOR)
        products = self._purge_targets(request.data.get("ids"))
        return Response(purge.purge_products(products, request.user, request.data.get("confirm", "")))

    def destroy(self, request, *args, **kwargs):
        # Sem histórico: apaga. Com histórico (LOJ-01): arquiva, para não quebrar pedidos e kits antigos.
        return Response(catalog.remove_product(self.get_object(), request.user))


class SKUAdminViewSet(RoleViewSetMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, mixins.RetrieveModelMixin,
                      mixins.DestroyModelMixin, viewsets.GenericViewSet):
    serializer_class = AdminSKUSerializer
    read_roles = ALL_STAFF
    write_roles = CATALOG_EDIT
    queryset = SKU.objects.select_related("stock", "product")

    def perform_create(self, serializer):
        if not serializer.validated_data.get("product"):
            raise DomainError("Informe o produto do SKU.")
        sku = serializer.save()
        StockLevel.objects.get_or_create(sku=sku)
        audit(self.request.user, "sku_created", sku)

    def perform_update(self, serializer):
        before = {k: getattr(serializer.instance, k) for k in ("price_cents", "member_price_cents", "cost_cents",
                                                                "promo_price_cents", "promo_starts_at", "promo_ends_at",
                                                                "min_price_cents")}
        box_before = self._box_profile(serializer.instance)
        sku = serializer.save()
        box_after = self._box_profile(sku)
        if box_after != box_before:
            audit(self.request.user, "sku_box_profile_changed", sku, changes={"before": box_before, "after": box_after})
        diff = {k: [str(v) if v is not None and not isinstance(v, int) else v,
                    str(getattr(sku, k)) if getattr(sku, k) is not None and not isinstance(getattr(sku, k), int) else getattr(sku, k)]
                for k, v in before.items() if getattr(sku, k) != v}
        if diff:
            audit(self.request.user, "sku_price_changed", sku, changes=diff)

    @staticmethod
    def _box_profile(sku) -> dict:
        return {"suitable_sizes": sku.suitable_sizes, "suitable_bite": sku.suitable_bite,
                "suitable_life_stages": sku.suitable_life_stages, "attributes_complete": sku.attributes_complete,
                "contains": sorted(sku.contains.values_list("code", flat=True))}

    def destroy(self, request, *args, **kwargs):
        return Response(catalog.remove_sku(self.get_object(), request.user))

    @action(detail=True, methods=["post"])
    def stock(self, request, pk=None):
        """Definir disponível (kind=set, vira ajuste com motivo), entrada (kind=entry) ou ajuste ± (kind=adjust)."""
        require_role(request.user, Roles.GESTOR, Roles.OPERACAO)
        from apps.inventory import services as stock

        sku = self.get_object()
        StockLevel.objects.get_or_create(sku=sku)
        try:
            qty = int(request.data.get("quantity"))
        except (TypeError, ValueError):
            raise DomainError("Quantidade inválida.")
        reason = (request.data.get("reason") or "").strip()
        kind = request.data.get("kind")
        if kind == "set":
            level = StockLevel.objects.get(sku=sku)
            if qty < 0:
                raise DomainError("A quantidade disponível não pode ser negativa.")
            delta = qty - level.available
            if delta:
                stock.adjust(sku, delta, actor=request.user,
                             reason=reason or f"Quantidade disponível definida no painel ({level.available} → {qty})")
        elif kind == "entry":
            stock.receive(sku, qty, actor=request.user, lot_code=request.data.get("lot_code") or "",
                          reason=reason or "Entrada de mercadoria (painel)")
        else:
            stock.adjust(sku, qty, actor=request.user, reason=reason)
        sku = SKU.objects.select_related("stock", "product").get(pk=sku.pk)
        return Response(AdminSKUSerializer(sku).data)


# ---------------------------------------------------------------- planos e ofertas


def _plan_payload(plan, econ_by_plan: dict) -> dict:
    from apps.plans.models import COMMITMENT_LABELS

    offers = []
    for o in plan.offers.prefetch_related("prices").order_by("-version")[:6]:
        offers.append({"id": o.pk, "version": o.version, "status": o.status, "status_label": o.get_status_display(),
                       "price_cents": o.price_cents, "shipping_cents": o.shipping_cents,
                       "prices": [{"commitment_months": p["commitment_months"],
                                   "label": COMMITMENT_LABELS.get(p["commitment_months"], ""),
                                   "price_cents": p["price_cents"]} for p in o.price_table()],
                       "benefits": o.benefits, "valid_from": o.valid_from, "valid_until": o.valid_until,
                       "approval_note": o.approval_note, "internal_notes": o.internal_notes})
    comps = []
    for c in plan.compositions.order_by("-version")[:4]:
        comps.append({"id": c.pk, "version": c.version, "status": c.status, "status_label": c.get_status_display(),
                      "valid_from": c.valid_from, "notes": c.notes,
                      "lines": [{"label": line.display_name, "quantity": line.quantity} for line in c.ordered_lines()]})
    current = plan.current_offer()
    stock_summary = None
    live = plan.current_composition()
    if live is not None:
        from apps.plans.box_stock import composition_stock

        st = composition_stock(live)
        stock_summary = {k: st[k] for k in ("composition_id", "version", "boxes_possible", "bottleneck",
                                            "estimated_cost_cents", "from_stock", "lines_without_product",
                                            "items_weight_g", "lines_without_weight")}
        fill = st["fill"]
        stock_summary["fill"] = {k: fill[k] for k in ("target_cents", "status", "empty_slots", "boxes_limit_reached")} \
            if fill else None
    return {"id": plan.pk, "code": plan.code, "stock": stock_summary, "name": plan.name, "tagline": plan.tagline, "purpose": plan.purpose,
            "description": plan.description, "max_cost_cents": plan.max_cost_cents, "highlight": plan.highlight,
            "is_active": plan.is_active, "base_item_count": plan.base_item_count,
            "hidden_commitments": sorted(plan.hidden_commitments or []),
            "box_weight_g": plan.box_weight_g,
            "box_length_cm": str(plan.box_length_cm) if plan.box_length_cm is not None else None,
            "box_width_cm": str(plan.box_width_cm) if plan.box_width_cm is not None else None,
            "box_height_cm": str(plan.box_height_cm) if plan.box_height_cm is not None else None,
            "current_offer_id": current.pk if current else None,
            "active_subscriptions": plan.subscriptions.filter(status="active").count(),
            "economics": econ_by_plan.get(plan.pk), "offers": offers, "compositions": comps}


_PLAN_FIELD_LABELS = {"max_cost_cents": "teto de custo", "base_item_count": "itens de referência",
                      "box_weight_g": "peso da caixa vazia", "box_length_cm": "comprimento da caixa",
                      "box_width_cm": "largura da caixa", "box_height_cm": "altura da caixa"}


def _positive_int(value, field):
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise DomainError(f"Valor inválido em {_PLAN_FIELD_LABELS[field]}.") from None
    if number < 0:
        raise DomainError(f"Valor inválido em {_PLAN_FIELD_LABELS[field]}.")
    return number


def _positive_cm(value, field):
    from decimal import Decimal, InvalidOperation

    if value in (None, ""):
        return None
    try:
        number = Decimal(str(value).replace(",", ".")).quantize(Decimal("0.1"))
    except InvalidOperation:
        raise DomainError(f"Medida inválida em {_PLAN_FIELD_LABELS[field]}.") from None
    if number <= 0 or number > 1000:
        raise DomainError(f"Medida inválida em {_PLAN_FIELD_LABELS[field]}.")
    return number


def _hidden_commitments(plan, value) -> list[int]:
    """Modalidades fora da loja. Pelo menos uma modalidade da oferta publicada precisa continuar à venda."""
    from apps.plans.models import COMMITMENT_LABELS

    try:
        hidden = sorted({int(m) for m in (value or [])})
    except (TypeError, ValueError):
        raise DomainError("Modalidade inválida.") from None
    if any(m not in COMMITMENT_LABELS for m in hidden):
        raise DomainError("Modalidade inválida.")
    offer = plan.current_offer()
    options = [row["commitment_months"] for row in offer.price_table()] if offer else list(COMMITMENT_LABELS)
    if options and all(m in hidden for m in options):
        raise DomainError("Deixe pelo menos uma modalidade à venda. Para tirar o box da loja, desmarque \"Ativo para venda\".")
    return hidden


class PlanAdminViewSet(viewsets.ViewSet):
    def list(self, request):
        require_role(request.user, *ALL_STAFF)
        from apps.plans.models import Plan

        econ = {e["plan_id"]: e for e in finance.plan_economics()} if has_role(request.user, *FINANCE, Roles.CURADOR) else {}
        return Response([_plan_payload(p, econ) for p in Plan.objects.order_by("sort")])

    def partial_update(self, request, pk=None):
        require_role(request.user, Roles.GESTOR)
        from apps.plans.models import Plan

        plan = get_object_or_404(Plan, pk=pk)
        editable = ["name", "tagline", "purpose", "description", "max_cost_cents", "highlight", "is_active", "base_item_count",
                    "box_weight_g", "box_length_cm", "box_width_cm", "box_height_cm"]
        changes = {}
        if "hidden_commitments" in request.data:
            hidden = _hidden_commitments(plan, request.data["hidden_commitments"])
            changes["hidden_commitments"] = [sorted(plan.hidden_commitments or []), hidden]
            plan.hidden_commitments = hidden
        for field in editable:
            if field in request.data:
                value = request.data[field]
                if field in ("max_cost_cents", "base_item_count", "box_weight_g"):
                    value = _positive_int(value, field)
                elif field in ("box_length_cm", "box_width_cm", "box_height_cm"):
                    value = _positive_cm(value, field)
                changes[field] = [getattr(plan, field), value]
                setattr(plan, field, value)
        plan.save()
        audit(request.user, "plan_changed", plan, changes={k: [str(a), str(b)] for k, (a, b) in changes.items()})
        econ = {e["plan_id"]: e for e in finance.plan_economics()}
        return Response(_plan_payload(plan, econ))

    @action(detail=True, methods=["post"])
    def offers(self, request, pk=None):
        """Cria nova versão de oferta (rascunho) com a tabela de preços por modalidade.

        Financeiro também cria (propõe preço pela Precificação de assinaturas); aprovar e publicar seguem só do gestor.
        """
        require_role(request.user, Roles.GESTOR, Roles.FINANCEIRO)
        from apps.plans.models import OfferPrice, OfferVersion, Plan
        from apps.plans.services import next_offer_version

        plan = get_object_or_404(Plan, pk=pk)
        prices = request.data.get("prices") or {}
        try:
            prices = {int(k): int(v) for k, v in prices.items() if v not in (None, "")}
        except (TypeError, ValueError):
            raise DomainError("Preços inválidos.")
        if not prices:
            raise DomainError("Informe ao menos o preço do Mensal.")
        base = plan.current_offer()
        with transaction.atomic():
            offer = OfferVersion.objects.create(
                plan=plan, version=next_offer_version(plan), price_cents=prices.get(1) or min(prices.values()),
                commitment_options=sorted(prices), shipping_cents=int(request.data.get("shipping_cents") or 0),
                benefits=request.data.get("benefits", base.benefits if base else ""),
                terms=base.terms if base else "", internal_notes=request.data.get("internal_notes", ""),
            )
            for months, cents in prices.items():
                OfferPrice.objects.create(offer=offer, commitment_months=months, price_cents=cents)
        audit(request.user, "offer_created", offer, changes={"prices": prices})
        return Response({"id": offer.pk, "version": offer.version}, status=201)


@api_view(["POST"])
def offer_action(request, pk: int, verb: str):
    from apps.plans import services
    from apps.plans.models import OfferVersion

    offer = get_object_or_404(OfferVersion, pk=pk)
    note = (request.data.get("note") or "").strip()
    if verb == "review":
        services.submit_offer_for_review(offer, request.user, note)
    elif verb == "approve":
        services.approve_offer(offer, request.user, note)
    elif verb == "publish":
        services.publish_offer(offer, request.user, None)
    elif verb == "archive":
        services.archive_offer(offer, request.user, note or "Arquivada pelo painel")
    else:
        raise DomainError("Ação desconhecida.")
    return Response({"ok": True})


@api_view(["POST"])
def composition_action(request, pk: int, verb: str):
    from apps.plans import services
    from apps.plans.models import CompositionVersion

    comp = get_object_or_404(CompositionVersion, pk=pk)
    actions = {"submit": services.submit_composition, "approve": services.approve_composition,
               "publish": services.publish_composition, "clone": services.clone_composition}
    if verb not in actions:
        raise DomainError("Ação desconhecida.")
    result = actions[verb](comp, request.user)
    return Response({"ok": True, "id": result.pk})


# ---------------------------------------------------------------- boards


def _customer(user) -> str:
    return user.full_name or user.email


def _archived(request) -> bool:
    return request.query_params.get("archived") in ("1", "true")


@api_view(["POST"])
def order_archive(request, pk, verb: str):
    """Tira do board (ou devolve) um pedido que já terminou. Não apaga nada."""
    require_role(request.user, *OPS)
    from apps.orders.models import Order

    board_cleanup.set_archived(get_object_or_404(Order, pk=pk), request.user, verb == "archive")
    return Response({"ok": True})


def _cleanup_target(kind: str, pk: int):
    from apps.curation.models import CycleKit
    from apps.orders.models import Order

    if kind == "orders":
        return get_object_or_404(Order.objects.select_related("user"), pk=pk)
    return get_object_or_404(CycleKit.objects.select_related("cycle", "dog"), pk=pk)


@api_view(["GET"])
def cleanup_delete_preview(request, kind: str, pk):
    """O que sai junto se o pedido/kit de teste for excluído e o que impede. Só gestor."""
    require_role(request.user, Roles.GESTOR)
    return Response(board_cleanup.preview(_cleanup_target(kind, pk)))


@api_view(["POST"])
def cleanup_delete(request, kind: str, pk):
    """Exclusão definitiva de pedido/kit de teste: {"confirm": "EXCLUIR"}. Só gestor."""
    require_role(request.user, Roles.GESTOR)
    return Response(board_cleanup.delete(_cleanup_target(kind, pk), request.user, request.data.get("confirm", "")))


@api_view(["GET"])
def board_orders(request):
    require_role(request.user, *OPS)
    from apps.orders.models import Order

    since = timezone.now() - timezone.timedelta(days=int(request.query_params.get("days") or 45))
    if _archived(request):
        qs = Order.objects.filter(archived_at__isnull=False)
    else:
        qs = Order.objects.filter(Q(created_at__gte=since) | Q(status__in=["paid", "fulfilling"]), archived_at__isnull=True)
    qs = qs.select_related("user").prefetch_related("lines", "shipments").order_by("-created_at")[:400]
    return Response([
        {"id": o.pk, "number": o.number, "status": o.status, "status_label": o.get_status_display(),
         "customer": _customer(o.user), "total_cents": o.total_cents, "items": sum(line.quantity for line in o.lines.all()),
         "coupon_code": o.coupon_code, "member_pricing": o.member_pricing, "created_at": o.created_at,
         "paid_at": o.paid_at, "billing_type": o.billing_type,
         "archived": o.archived_at is not None, "can_archive": board_cleanup.can_archive(o),
         "shipment": next(({"id": s.pk, "number": s.number, "status": s.status, "tracking_code": s.tracking_code}
                           for s in o.shipments.all() if s.resend_of_id is None), None)}
        for o in qs
    ])


@api_view(["POST"])
def order_cancel(request, pk: int):
    require_role(request.user, Roles.GESTOR, Roles.OPERACAO, Roles.ATENDIMENTO)
    from apps.orders.services import cancel_unpaid_order

    if not cancel_unpaid_order(pk, reason=(request.data.get("reason") or "Cancelado pelo painel"), actor=request.user):
        raise DomainError("Só pedidos aguardando pagamento podem ser cancelados aqui. Pedido pago exige estorno.")
    return Response({"ok": True})


@api_view(["POST"])
def order_cancel_paid(request, pk: int):
    """Cancela pedido pago antes do envio. Pode devolver ao cliente o que ainda não foi estornado."""
    from apps.orders.models import Order
    from apps.orders.services import cancel_paid_order

    require_role(request.user, Roles.GESTOR, Roles.FINANCEIRO)
    get_object_or_404(Order, pk=pk)
    cancel_paid_order(pk, actor=request.user, reason=request.data.get("reason") or "",
                      refund_remaining=bool(request.data.get("refund_remaining")),
                      key=str(request.data.get("key") or "")[:60])
    return Response({"ok": True})


@api_view(["GET"])
def board_curation(request):
    require_role(request.user, *OPS)
    from apps.curation.models import CycleKit
    from apps.curation.services import kit_cost_cents, kit_plan, kit_value

    limits: dict = {}
    since = timezone.now() - timezone.timedelta(days=60)
    if _archived(request):
        qs = CycleKit.objects.filter(archived_at__isnull=False)
    else:
        qs = CycleKit.objects.filter(Q(created_at__gte=since) | ~Q(status="closed"), archived_at__isnull=True)
    qs = (qs.select_related("dog", "cycle__subscription__user", "cycle__plan", "composition__plan")
          .prefetch_related("lines__sku__product").order_by("-created_at")[:300])
    out = []
    for k in qs:
        plan = kit_plan(k)
        lines = [line for line in k.lines.all() if line.status == "active"]
        out.append({"id": k.pk, "code": k.cycle.code, "status": k.status, "status_label": k.get_status_display(),
                    "dog": k.dog.name, "customer": _customer(k.cycle.subscription.user), "plan": plan.name if plan else "",
                    "plan_code": plan.code if plan else "", "cost_cents": kit_cost_cents(k),
                    "max_cost_cents": plan.max_cost_cents if plan else None, "review_reasons": k.review_reasons,
                    "value": kit_value(k, lines=lines, limits_by_plan=limits),
                    "lines": [{"sku_code": line.sku.code, "name": line.sku.display_name, "quantity": line.quantity}
                              for line in lines],
                    "created_at": k.created_at, "archived": k.archived_at is not None,
                    "ship_on": k.cycle.ship_on, "expected_delivery_on": k.cycle.expected_delivery_on,
                    "can_archive": board_cleanup.can_archive(k)})
    return Response(out)


@api_view(["POST"])
def kit_action(request, pk: int, verb: str):
    from apps.curation import services
    from apps.curation.models import CycleKit

    kit = get_object_or_404(CycleKit, pk=pk)
    note = (request.data.get("note") or "").strip()
    if verb == "approve":
        services.approve_kit(kit, actor=request.user, note=note)
    elif verb == "reject":
        services.reject_kit(kit, actor=request.user, note=note)
    elif verb == "close":
        services.close_kit(kit, actor=request.user)
    elif verb == "regenerate":
        require_role(request.user, Roles.CURADOR, Roles.GESTOR)
        services.generate_kit(kit.cycle, actor=request.user, regenerate=True)
    elif verb in ("archive", "unarchive"):
        require_role(request.user, *OPS)
        board_cleanup.set_archived(kit, request.user, verb == "archive")
    else:
        raise DomainError("Ação desconhecida.")
    return Response({"ok": True})


@api_view(["GET"])
def board_shipping(request):
    require_role(request.user, *OPS)
    from apps.logistics.models import Shipment
    from apps.logistics.services import UNSHIPPED, box_payment, is_box

    since = timezone.now() - timezone.timedelta(days=30)
    if _archived(request):
        qs = Shipment.objects.filter(archived_at__isnull=False)
    else:
        qs = Shipment.objects.filter(Q(created_at__gte=since) | ~Q(status__in=["delivered", "canceled"]),
                                     archived_at__isnull=True)
    qs = (qs.select_related("user", "order", "cycle").prefetch_related("lines", "cycle__payments").order_by("created_at")[:400])
    return Response([
        {"id": s.pk, "number": s.number, "kind": s.kind, "kind_label": s.get_kind_display(), "status": s.status,
         "status_label": s.get_status_display(), "customer": _customer(s.user),
         "reference": s.order.number if s.order else (s.cycle.code if s.cycle else ""),
         "items": sum(line.quantity for line in s.lines.all()), "carrier": s.carrier, "tracking_code": s.tracking_code,
         "city": (s.shipping_address or {}).get("city", ""), "divergences": s.divergences, "created_at": s.created_at,
         "shipped_at": s.shipped_at, "archived": s.archived_at is not None,
         "ship_on": s.cycle.ship_on if s.cycle else None,
         "expected_delivery_on": s.cycle.expected_delivery_on if s.cycle else None,
         "box_refunded": is_box(s) and s.status in UNSHIPPED and box_payment(s.cycle)["full"],
         "can_archive": board_cleanup.can_archive(s)}
        for s in qs
    ])


@api_view(["POST"])
def shipment_action(request, pk: int, verb: str):
    from apps.logistics import services
    from apps.logistics.models import Shipment

    shipment = get_object_or_404(Shipment, pk=pk)
    if verb == "start":
        services.start_picking(shipment, actor=request.user)
    elif verb == "check":
        from rest_framework import serializers

        class CountSerializer(serializers.Serializer):
            counted = serializers.DictField(child=serializers.IntegerField(min_value=0), allow_empty=False)

        payload = CountSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        services.check_shipment(shipment, payload.validated_data["counted"], actor=request.user)
    elif verb == "label":
        carrier = (request.data.get("carrier") or "").strip()
        tracking = (request.data.get("tracking_code") or "").strip()
        if not carrier or not tracking:
            raise DomainError("Informe transportador e código de rastreio.")
        services.register_label(shipment, carrier=carrier, tracking_code=tracking, actor=request.user,
                                tracking_url=request.data.get("tracking_url") or "")
    elif verb == "buy_label":
        from apps.logistics import labels

        labels.buy_label(shipment, actor=request.user, service_id=request.data.get("service_id"),
                         expected_cents=request.data.get("expected_cents"))
    elif verb == "cancel_label":
        from apps.logistics import labels

        labels.cancel_label(shipment, actor=request.user, reason=request.data.get("reason") or "")
    elif verb == "print_label":
        from apps.logistics import printing

        require_role(request.user, Roles.GESTOR, Roles.OPERACAO)
        printing.enqueue(shipment, source="manual", actor=request.user)
    elif verb == "sync_label":
        from apps.logistics import labels

        labels.sync_label(shipment, actor=request.user)
    elif verb == "cancel":
        services.cancel_box_shipment(shipment, actor=request.user, reason=request.data.get("reason") or "")
    elif verb == "ship":
        services.ship(shipment, actor=request.user)
    elif verb == "deliver":
        services.mark_delivered(shipment, actor=request.user, source=request.data.get("source") or "operation")
    elif verb in ("archive", "unarchive"):
        require_role(request.user, *OPS)
        board_cleanup.set_archived(shipment, request.user, verb == "archive")
    elif verb in ("incident", "return"):
        from .fulfillment import shipment_extra

        shipment_extra(request, shipment, verb)
    else:
        raise DomainError("Ação desconhecida.")
    return Response({"ok": True})


@api_view(["GET"])
def subscriptions_list(request):
    require_role(request.user, *ALL_STAFF)
    from apps.subscriptions.models import Subscription

    qs = Subscription.objects.select_related("user", "dog", "plan", "sku__product").order_by("-created_at")
    for key in ("status", "kind"):
        if request.query_params.get(key):
            qs = qs.filter(**{key: request.query_params[key]})
    if request.query_params.get("plan"):
        qs = qs.filter(plan__code=request.query_params["plan"])
    if request.query_params.get("q"):
        q = request.query_params["q"]
        qs = qs.filter(Q(user__full_name__icontains=q) | Q(user__email__icontains=q) | Q(dog__name__icontains=q))
    return Response([
        {"id": s.pk, "number": s.number, "kind": s.kind, "status": s.status, "status_label": s.get_status_display(),
         "customer": _customer(s.user), "email": s.user.email, "dog": s.dog.name if s.dog else None,
         "plan": s.plan.name if s.plan else (s.sku.display_name if s.sku else ""),
         "plan_code": s.plan.code if s.plan else None, "commitment_months": s.commitment_months,
         "commitment_ends_on": s.commitment_ends_on, "price_cents": s.price_cents, "started_at": s.started_at,
         "next_billing_date": s.next_billing_date, "cancel_effective_date": s.cancel_effective_date}
        for s in qs[:500]
    ])


@api_view(["GET"])
def alerts_list(request):
    require_role(request.user, *ALL_STAFF)
    from apps.core.models import OperationalAlert

    qs = OperationalAlert.objects.exclude(status="resolved").order_by("-created_at")[:50]
    return Response([{"id": a.pk, "kind": a.kind, "kind_label": a.get_kind_display(), "title": a.title,
                      "detail": a.detail, "status": a.status, "created_at": a.created_at} for a in qs])
