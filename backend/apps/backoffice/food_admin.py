"""/admin › Produtos › Rações (18/12/2026): fórmulas, pesos, fornecedores, preços, disponibilidade e abastecimento.

Usa o catálogo de sempre (Product, SKU, fotos, categorias) e Compras (fornecedores, vínculos). Nada aqui é um sistema
de produtos separado: uma ração é um Product com ficha (FoodDetails) e SKUs sob demanda.
"""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Prefetch, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.text import slugify
from rest_framework import parsers
from rest_framework.decorators import api_view, parser_classes
from rest_framework.response import Response

from apps.catalog import member_pricing
from apps.catalog.models import (FOOD_SIZE_LABELS, FOOD_STAGE_LABELS, SKU, Category, CommercialStatus, FoodDetails,
                                 Product, Purpose, SupplyMode, category_options)
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, get_setting, has_role, require_role
from apps.purchasing import on_demand
from apps.purchasing.models import LeadUnit, Supplier, SupplierCostChange, SupplierProductLink, SupplyRequest

VIEW = tuple(Roles.ALL)
CATALOG = (Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR)
COMMERCIAL = (Roles.GESTOR, Roles.FINANCEIRO)  # custos, preços e fornecedores
PUBLISH = (Roles.GESTOR,)
SUPPLY = (Roles.GESTOR, Roles.OPERACAO, Roles.FINANCEIRO)

FOOD_FIELDS = ("line", "flavor", "breed", "composition", "nutrition", "feeding_guide")
LIST_FIELDS = ("life_stages", "sizes", "features")
PRODUCT_FIELDS = ("name", "brand", "short_description", "description", "conservation")


def _name(user) -> str:
    return (user.full_name or user.email) if user else ""


def _food_products():
    return (Product.objects.filter(food__isnull=False).select_related("food", "category__parent")
            .prefetch_related("images",
                              Prefetch("skus", queryset=SKU.objects.select_related("stock", "commercial_status_by")
                                       .prefetch_related(Prefetch("supplier_links", queryset=SupplierProductLink.objects
                                                                  .select_related("supplier", "cost_updated_by")))
                                       .order_by("net_weight_g", "code")))
            .order_by("brand", "name"))


def _stale(sku) -> bool:
    days = int(get_setting("on_demand_confirmation_days", 7) or 7)
    return bool(sku.on_demand and sku.commercial_status == CommercialStatus.AVAILABLE and
                (sku.commercial_status_at is None or sku.commercial_status_at < timezone.now() - timedelta(days=days)))


def _offer_dict(lk: SupplierProductLink) -> dict:
    return {"id": lk.pk, "supplier_id": lk.supplier_id, "supplier": lk.supplier.display_name,
            "supplier_code": lk.supplier_code, "gtin": lk.gtin, "is_primary": lk.is_primary, "is_active": lk.is_active,
            "cost_cents": lk.cost_cents, "inbound_freight_cents": lk.inbound_freight_cents,
            "effective_cost_cents": lk.effective_cost_cents, "lead_time_value": lk.lead_time_value,
            "lead_time_unit": lk.lead_time_unit, "lead_time_business": lk.lead_time_business,
            "lead_time_days": lk.lead_time_days, "lead_time_label": lk.lead_time_label, "available": lk.available,
            "min_order_qty": lk.min_order_qty, "commercial_terms": lk.commercial_terms,
            "cost_updated_at": lk.cost_updated_at, "cost_updated_by": _name(lk.cost_updated_by)}


def _margin(sku, items, units, show: bool) -> dict | None:
    """Margem da variação pela precificação da loja (tributos, taxa de pagamento, custos por produto/pedido)."""
    if not show or not sku.price_cents or not sku.cost_cents:
        return None
    from .product_pricing import unit_breakdown

    b = unit_breakdown(price_cents=sku.price_cents, cost_cents=sku.cost_cents, items=items, per_order_units=units)
    out = {"gross": b["gross_margin"], "contribution": b["contribution_margin"],
           "contribution_cents": b["contribution_cents"], "missing": b["missing"]}
    if sku.promo_active():
        p = unit_breakdown(price_cents=sku.promo_price_cents, cost_cents=sku.cost_cents, items=items,
                           per_order_units=units)
        out["promo_contribution"] = p["contribution_margin"]
    return out


def _sku_dict(s: SKU, *, items=None, units=1.0, show_cost=False, member_bp: int | None = None) -> dict:
    offer = s.supply_offer()
    level = getattr(s, "stock", None)
    return {
        "id": s.pk, "code": s.code, "variant_name": s.variant_name, "net_weight_g": s.net_weight_g,
        "weight_g": s.weight_g, "length_cm": s.length_cm, "width_cm": s.width_cm, "height_cm": s.height_cm,
        **{f: getattr(s, f) for f in SKU_FLAGS},
        "gtin": s.gtin, "price_cents": s.price_cents, "member_price_cents": s.member_price_cents,
        "member_price_auto": s.member_price_auto, "member_discount_bp": member_bp,
        "promo_price_cents": s.promo_price_cents, "promo_starts_at": s.promo_starts_at, "promo_ends_at": s.promo_ends_at,
        "promo_active": s.promo_active(), "min_price_cents": s.min_price_cents,
        "cost_cents": s.cost_cents if show_cost else None, "is_active": s.is_active, "supply_mode": s.supply_mode,
        "commercial_status": s.commercial_status, "commercial_status_label": s.get_commercial_status_display(),
        "commercial_status_at": s.commercial_status_at, "commercial_status_by": _name(s.commercial_status_by),
        "stale": _stale(s), "supply_notes": s.supply_notes, "image": s.image.url if s.image else None,
        "sellable": s.is_sellable(), "lead_time_days": offer.lead_time_days if offer else None,
        "lead_time_label": offer.lead_time_label if offer else "",
        "extra_days": (offer.lead_time_days + on_demand.prep_days()) if (offer and s.on_demand) else None,
        "supplier": offer.supplier.display_name if offer else "",
        "offers": [_offer_dict(lk) for lk in s.supplier_offers()] if show_cost else
        [{"id": lk.pk, "supplier": lk.supplier.display_name, "is_primary": lk.is_primary, "available": lk.available,
          "lead_time_label": lk.lead_time_label} for lk in s.supplier_offers()],
        "physical": level.physical if level else 0, "reserved": level.reserved if level else 0,
        "margin": _margin(s, items, units, show_cost),
    }


def _product_dict(p: Product, *, full=False, items=None, units=1.0, show_cost=False) -> dict:
    food = p.food
    skus = list(p.skus.all())
    active = [s for s in skus if s.is_active]
    out = {
        "id": p.pk, "name": p.name, "slug": p.slug, "brand": p.brand, "line": food.line, "flavor": food.flavor,
        "source_code": food.source_code, "category_id": p.category_id, "category": p.category.path,
        "published": p.is_active, "picture": p.picture, "life_stages": food.life_stages, "sizes": food.sizes,
        "breed": food.breed, "features": food.features,
        "variations": len(skus), "active_variations": len(active),
        "archived": not p.is_active and bool(skus) and not active,
        "sellable_variations": sum(1 for s in active if s.is_sellable()),
        "unavailable_variations": sum(1 for s in active if s.on_demand and not s.on_demand_ready()),
        "stale_variations": sum(1 for s in active if _stale(s)),
        "from_price_cents": min((s.price_cents for s in active if s.price_cents), default=None),
        "weights": [s.variant_name or s.code for s in active],
        "publish_problems": on_demand.publish_problems(p) if not p.is_active else [],
    }
    if full:
        member_bp = member_pricing.discount_bp(p.category, member_pricing.load_rule())
        out.update({"short_description": p.short_description, "description": p.description,
                    "conservation": p.conservation, "composition": food.composition, "nutrition": food.nutrition,
                    "feeding_guide": food.feeding_guide, "species": food.species,
                    "images": [{"id": i.pk, "url": i.image.url} for i in p.images.all() if i.image],
                    "is_recurring_food": p.is_recurring_food,
                    "skus": [_sku_dict(s, items=items, units=units, show_cost=show_cost, member_bp=member_bp) for s in skus]})
    return out


def _pricing_ctx(user):
    show = has_role(user, *COMMERCIAL)
    if not show:
        return False, None, 1.0
    from .product_pricing import _items, items_per_order

    return True, _items(), items_per_order()[0]


def _lookups() -> dict:
    return {
        "categories": category_options(),
        "suppliers": [{"id": s.pk, "name": s.display_name} for s in Supplier.objects.filter(is_active=True)],
        "sizes": [{"value": k, "label": v} for k, v in FOOD_SIZE_LABELS.items()],
        "life_stages": [{"value": k, "label": v} for k, v in FOOD_STAGE_LABELS.items()],
        "statuses": [{"value": v, "label": label} for v, label in CommercialStatus.choices],
        "supply_statuses": [{"value": v, "label": label} for v, label in SupplyRequest.Status.choices],
        "problems": [{"value": v, "label": label} for v, label in SupplyRequest.Problem.choices if v],
        "prep_days": on_demand.prep_days(),
    }


def indicators() -> dict:
    products = list(_food_products())
    skus = [s for p in products for s in p.skus.all()]
    open_reqs = SupplyRequest.objects.filter(status__in=SupplyRequest.OPEN)
    late = [r for r in open_reqs if r.is_late]
    pending_value = sum((r.expected_unit_cost_cents or 0) * r.pending_quantity for r in open_reqs)
    since = timezone.now() - timedelta(days=90)
    from apps.orders.models import OrderLine

    sold = (OrderLine.objects.filter(sku__product__food__isnull=False, order__paid_at__gte=since)
            .exclude(order__status__in=["canceled", "refunded"]))
    by_brand = list(sold.values("sku__product__brand").annotate(units=Sum("quantity"))
                    .order_by("-units"))
    revenue_by_brand: dict[str, int] = {}
    revenue_by_product: dict[tuple, list] = {}
    for line in sold.select_related("sku__product"):
        brand = line.sku.product.brand or "Sem marca"
        revenue_by_brand[brand] = revenue_by_brand.get(brand, 0) + line.total_cents
        key = (line.sku.product_id, line.sku.product.name)
        row = revenue_by_product.setdefault(key, [0, 0])
        row[0] += line.quantity
        row[1] += line.total_cents
    return {
        "formulas": len(products), "variations": len(skus),
        "active": sum(1 for p in products if p.is_active),
        "drafts": sum(1 for p in products if not p.is_active),
        "unavailable": sum(1 for s in skus if s.is_active and s.on_demand and not s.on_demand_ready()),
        "stale": sum(1 for s in skus if s.is_active and _stale(s)),
        "awaiting_supply": open_reqs.count(), "late_supply": len(late), "pending_purchase_cents": pending_value,
        "sales_by_brand": [{"brand": r["sku__product__brand"] or "Sem marca", "units": r["units"],
                            "revenue_cents": revenue_by_brand.get(r["sku__product__brand"] or "Sem marca", 0)}
                           for r in by_brand],
        "sales_by_formula": sorted([{"product_id": k[0], "name": k[1], "units": v[0], "revenue_cents": v[1]}
                                    for k, v in revenue_by_product.items()], key=lambda r: -r["revenue_cents"])[:10],
    }


# ---------------------------------------------------------------- fórmulas


@api_view(["GET", "POST"])
def food_list(request):
    require_role(request.user, *VIEW)
    if request.method == "POST":
        require_role(request.user, *CATALOG)
        return Response(_create_product(request.data, request.user), status=201)
    show, _, _ = _pricing_ctx(request.user)
    qs = _food_products()
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(brand__icontains=q) | Q(skus__code__icontains=q)).distinct()
    return Response({"products": [_product_dict(p) for p in qs], "indicators": indicators(), "lookups": _lookups(),
                     "can": {"catalog": has_role(request.user, *CATALOG), "commercial": show,
                             "publish": has_role(request.user, *PUBLISH), "supply": has_role(request.user, *SUPPLY)}})


def _clean_list(value, allowed=None) -> list[str]:
    if not isinstance(value, list):
        raise DomainError("Lista inválida.")
    out = [str(v).strip()[:60] for v in value if str(v).strip()]
    if allowed is not None and any(v not in allowed for v in out):
        raise DomainError("Valor fora da lista.")
    return sorted(set(out)) if allowed is not None else list(dict.fromkeys(out))


def _apply_food(product: Product, food: FoodDetails, data: dict) -> None:
    for f in PRODUCT_FIELDS:
        if f in data:
            setattr(product, f, (data.get(f) or "").strip())
    if "category_id" in data:
        cat = Category.objects.filter(pk=data.get("category_id"), is_archived=False).first()
        if cat is None:
            raise DomainError("Escolha uma categoria ativa.")
        product.category = cat
    if "slug" in data and data.get("slug"):
        slug = slugify(data["slug"])[:50]
        if Product.objects.filter(slug=slug).exclude(pk=product.pk).exists():
            raise DomainError("Este endereço (slug) já é de outro produto.")
        product.slug = slug
    if not product.name:
        raise DomainError("Informe o nome da fórmula.")
    for f in FOOD_FIELDS:
        if f in data:
            setattr(food, f, (data.get(f) or "").strip())
    if "life_stages" in data:
        food.life_stages = _clean_list(data["life_stages"], FOOD_STAGE_LABELS)
    if "sizes" in data:
        food.sizes = _clean_list(data["sizes"], FOOD_SIZE_LABELS)
    if "features" in data:
        food.features = _clean_list(data["features"])


@transaction.atomic
def _create_product(data: dict, user) -> dict:
    from apps.catalog.food_catalog import food_category

    product = Product(category=food_category(), is_active=False, is_recurring_food=True)
    food = FoodDetails()
    _apply_food(product, food, data)
    if not product.slug:
        base = slugify(f"{product.brand} {product.name}" if product.brand and product.brand not in product.name
                       else product.name)[:45] or "racao"
        slug, i = base, 2
        while Product.objects.filter(slug=slug).exists():
            slug, i = f"{base}-{i}", i + 1
        product.slug = slug
    product.save()
    food.product = product
    food.save()
    audit(user, "food_product_created", product)
    return _detail(product.pk, user)


def _detail(pk: int, user) -> dict:
    show, items, units = _pricing_ctx(user)
    p = get_object_or_404(_food_products(), pk=pk)
    out = _product_dict(p, full=True, items=items, units=units, show_cost=show)
    out["publish_problems"] = on_demand.publish_problems(p)
    if show:
        out["cost_history"] = [
            {"at": c.created_at, "sku": c.link.sku.code, "supplier": c.link.supplier.display_name,
             "before_cents": c.before_cents, "after_cents": c.after_cents,
             "freight_before_cents": c.freight_before_cents, "freight_after_cents": c.freight_after_cents,
             "by": _name(c.actor), "reason": c.reason}
            for c in SupplierCostChange.objects.filter(link__sku__product=p).select_related(
                "link__sku", "link__supplier", "actor")[:50]]
    return out


# Fornecedor do peso e histórico de custo manual são configuração da ração, não venda: somem junto com o SKU.
FOOD_CONFIG = ("purchasing.supplierproductlink", "purchasing.skucostchange")


def _remove_food(product: Product, user) -> dict:
    """Ração nunca vendida (sem pedido, assinatura, abastecimento, nota de compra): apaga de vez, com fotos, ficha e
    fornecedores. Com histórico: arquiva (sai da loja, pesos inativos), como em Produtos (LOJ-01)."""
    from .catalog import remove_product

    return remove_product(product, user, FOOD_CONFIG)


@api_view(["POST"])
def food_remove(request):
    """Exclui várias fórmulas: {"ids": [...]}. Cada uma é apagada ou arquivada conforme o histórico."""
    require_role(request.user, *CATALOG)
    deleted, archived = [], []
    for p in Product.objects.filter(pk__in=request.data.get("ids") or [], food__isnull=False):
        pk, name = p.pk, p.name
        r = _remove_food(p, request.user)
        (deleted if r["result"] == "deleted" else archived).append({"id": pk, "name": name, "message": r["message"]})
    return Response({"deleted": deleted, "archived": archived})


@api_view(["GET", "PATCH", "DELETE"])
def food_detail(request, pk: int):
    require_role(request.user, *VIEW)
    if request.method == "DELETE":
        require_role(request.user, *CATALOG)
        return Response(_remove_food(get_object_or_404(Product, pk=pk, food__isnull=False), request.user))
    if request.method == "PATCH":
        require_role(request.user, *CATALOG)
        product = get_object_or_404(Product.objects.select_related("food"), pk=pk, food__isnull=False)
        with transaction.atomic():
            _apply_food(product, product.food, request.data)
            product.save()
            product.food.save()
        audit(request.user, "food_product_changed", product, changes={k: request.data.get(k) for k in request.data
                                                                        if k in PRODUCT_FIELDS + FOOD_FIELDS})
    return Response(_detail(pk, request.user))


@api_view(["POST"])
def food_publish(request):
    """Publica/despublica uma ou várias fórmulas: {"ids": [...], "published": true}. Publicar exige dados completos."""
    require_role(request.user, *PUBLISH)
    ids = request.data.get("ids") or []
    published = bool(request.data.get("published"))
    done, errors = [], []
    for p in Product.objects.filter(pk__in=ids, food__isnull=False):
        try:
            on_demand.set_published(p, published, request.user)
            done.append(p.pk)
        except DomainError as exc:
            errors.append({"id": p.pk, "name": p.name, "error": exc.message})
    return Response({"done": done, "errors": errors})


@api_view(["POST"])
def food_import(request):
    require_role(request.user, Roles.GESTOR)
    from apps.catalog.food_catalog import import_initial_catalog

    return Response(import_initial_catalog(request.user))


# ---------------------------------------------------------------- pesos (SKUs)

SKU_TEXT = ("gtin", "supply_notes")
SKU_INTS = ("weight_g", "net_weight_g")
SKU_FLAGS = ("can_rotate", "can_stack", "is_fragile", "needs_protection", "ships_in_own_package", "ships_alone")
SKU_DECIMALS = ("length_cm", "width_cm", "height_cm")
SKU_PRICES = ("price_cents", "member_price_cents", "promo_price_cents", "min_price_cents")


def _apply_sku(sku: SKU, data: dict, user) -> None:
    from decimal import Decimal, InvalidOperation

    keys = SKU_PRICES + ("member_price_auto", "promo_starts_at", "promo_ends_at")
    if any(k in data for k in keys):
        require_role(user, *COMMERCIAL)
        from .serializers import AdminSKUSerializer

        ser = AdminSKUSerializer(sku, data={k: data[k] for k in keys if k in data}, partial=True)
        if not ser.is_valid():
            msgs = [m for v in ser.errors.values() for m in (v if isinstance(v, list) else [v])]
            raise DomainError(" ".join(str(m) for m in msgs))
        for k, v in ser.validated_data.items():
            setattr(sku, k, v)
    for f in SKU_TEXT:
        if f in data:
            value = "".join(ch for ch in str(data.get(f) or "") if ch.isdigit()) if f == "gtin" else str(data.get(f) or "")
            if f == "gtin" and value and len(value) not in (8, 12, 13, 14):
                raise DomainError("EAN/GTIN deve ter 8, 12, 13 ou 14 dígitos.")
            setattr(sku, f, value[:300])
    for f in SKU_INTS:
        if f in data:
            setattr(sku, f, on_demand._int_or_none(data.get(f), "Peso"))
    for f in SKU_FLAGS:
        if f in data:
            setattr(sku, f, bool(data[f]))
    for f in SKU_DECIMALS:
        if f in data:
            raw = data.get(f)
            try:
                setattr(sku, f, None if raw in (None, "") else Decimal(str(raw).replace(",", ".")))
            except InvalidOperation as exc:
                raise DomainError("Medida inválida.") from exc
    if "variant_name" in data:
        sku.variant_name = (data.get("variant_name") or "")[:80]
    if "is_active" in data:
        sku.is_active = bool(data["is_active"])
    if "supply_mode" in data:
        if data["supply_mode"] not in SupplyMode.values:
            raise DomainError("Modelo de abastecimento inválido.")
        sku.supply_mode = data["supply_mode"]


@api_view(["POST"])
def food_sku_create(request, pk: int):
    """Novo peso: {"net_weight_g": 7500}. O SKU é o código-base da fórmula + gramas (ex.: RAC-RC-01-7500)."""
    require_role(request.user, *CATALOG)
    from apps.catalog.food_catalog import dog_sizes, sku_code, weight_label

    product = get_object_or_404(Product.objects.select_related("food"), pk=pk, food__isnull=False)
    grams = on_demand._int_or_none(request.data.get("net_weight_g"), "Peso líquido")
    if not grams:
        raise DomainError("Informe o peso líquido em gramas (2,5 kg = 2500).")
    base = product.food.source_code or (request.data.get("code_base") or "").strip().upper()
    if not base:
        raise DomainError("Informe o código-base da fórmula (ex.: RAC-RC-09) para gerar o SKU.")
    code = (request.data.get("code") or sku_code(base, grams)).strip().upper()
    if SKU.objects.filter(code=code).exists():
        raise DomainError(f"O SKU {code} já existe. Cada peso tem um SKU único.")
    with transaction.atomic():
        if not product.food.source_code:
            product.food.source_code = base[:20]
            product.food.save(update_fields=["source_code", "updated_at"])
        sku = SKU(product=product, code=code, variant_name=weight_label(grams), net_weight_g=grams,
                  unit_description="1 pacote", supply_mode=SupplyMode.ON_DEMAND,
                  commercial_status=CommercialStatus.AWAITING, purpose=Purpose.STORE,
                  suitable_sizes=dog_sizes(product.food.sizes))
        _apply_sku(sku, {k: v for k, v in request.data.items() if k not in ("net_weight_g", "code")}, request.user)
        sku.save()
    audit(request.user, "food_sku_created", sku)
    return Response(_detail(pk, request.user), status=201)


@api_view(["PATCH", "DELETE"])
def food_sku(request, sku_id: int):
    require_role(request.user, *CATALOG, *COMMERCIAL)
    sku = get_object_or_404(SKU.objects.select_related("product"), pk=sku_id, product__food__isnull=False)
    if request.method == "DELETE":
        require_role(request.user, *CATALOG)
        from .catalog import remove_sku

        product_id = sku.product_id
        result = remove_sku(sku, request.user, FOOD_CONFIG)
        return Response({**result, "detail": _detail(product_id, request.user)})
    with transaction.atomic():
        _apply_sku(sku, request.data, request.user)
        sku.save()
        if sku.supply_mode == SupplyMode.ON_DEMAND:
            on_demand.sync_sku_cost(sku)
    audit(request.user, "food_sku_changed", sku, changes={k: str(v) for k, v in request.data.items()})
    return Response(_detail(sku.product_id, request.user))


@api_view(["POST"])
@parser_classes([parsers.MultiPartParser, parsers.FormParser])
def food_sku_image(request, sku_id: int):
    require_role(request.user, *CATALOG)
    sku = get_object_or_404(SKU, pk=sku_id, product__food__isnull=False)
    file = request.FILES.get("image")
    if file is None:
        if request.data.get("remove"):
            sku.image = None
            sku.save(update_fields=["image", "updated_at"])
            return Response(_detail(sku.product_id, request.user))
        raise DomainError("Escolha a foto da embalagem.")
    from django.core.exceptions import ValidationError
    from django.forms import ImageField as ImageFormField

    try:
        ImageFormField().clean(file)
    except ValidationError as exc:
        raise DomainError("Arquivo não é uma imagem válida (use JPG, PNG ou WebP).") from exc
    file.seek(0)
    sku.image = file
    sku.save(update_fields=["image", "updated_at"])
    return Response(_detail(sku.product_id, request.user))


@api_view(["POST"])
def food_availability(request):
    """Disponibilidade em lote: {"sku_ids": [...], "status": "available", "note": "..."}."""
    require_role(request.user, *CATALOG, *COMMERCIAL)
    skus = list(SKU.objects.filter(pk__in=request.data.get("sku_ids") or [], product__food__isnull=False))
    if not skus:
        raise DomainError("Escolha os pesos.")
    count = on_demand.set_commercial_status(skus, request.data.get("status"), request.user,
                                            note=(request.data.get("note") or "").strip())
    return Response({"updated": count})


@api_view(["POST", "PATCH"])
def food_offer(request, sku_id: int, link_id: int | None = None):
    """Fornecedor do peso: cria (POST) ou altera (PATCH) custo, prazo, disponibilidade, principal."""
    require_role(request.user, *COMMERCIAL)
    sku = get_object_or_404(SKU, pk=sku_id, product__food__isnull=False)
    link = get_object_or_404(SupplierProductLink, pk=link_id, sku=sku) if link_id else None
    on_demand.save_offer(sku, request.data, request.user, link=link)
    return Response(_detail(sku.product_id, request.user))


# ---------------------------------------------------------------- abastecimento


def _req_dict(r: SupplyRequest, show_cost: bool) -> dict:
    order, cycle = r.order, r.food_cycle
    user = order.user if order else (cycle.subscription.user if cycle else None)
    alternatives = [{"id": lk.pk, "supplier": lk.supplier.display_name, "available": lk.available,
                     "effective_cost_cents": lk.effective_cost_cents if show_cost else None,
                     "lead_time_label": lk.lead_time_label}
                    for lk in r.sku.supplier_offers() if lk.pk != r.supplier_link_id]
    return {
        "id": r.pk, "status": r.status, "status_label": r.get_status_display(), "late": r.is_late,
        "order_id": order.pk if order else None, "order_number": order.number if order else "",
        "order_status": order.get_status_display() if order else "",
        "cycle": cycle.code if cycle else "", "customer": (user.full_name or user.email) if user else "",
        "product": r.sku.product.name, "sku": r.sku.code, "weight": r.sku.variant_name, "quantity": r.quantity,
        "received_quantity": r.received_quantity, "rejected_quantity": r.rejected_quantity,
        "pending_quantity": r.pending_quantity,
        "supplier_id": r.supplier_id, "supplier": r.supplier.display_name if r.supplier_id else "",
        "supplier_code": r.supplier_code,
        "expected_unit_cost_cents": r.expected_unit_cost_cents if show_cost else None,
        "actual_unit_cost_cents": r.actual_unit_cost_cents if show_cost else None,
        "sold_at": r.sold_at, "due_at": r.due_at, "requested_at": r.requested_at,
        "supplier_order_ref": r.supplier_order_ref, "expected_at": r.expected_at, "received_at": r.received_at,
        "invoice_ref": r.invoice_ref, "lot_code": r.lot_code, "expires_on": r.expires_on,
        "tracks_lots": r.sku.tracks_lots, "problem": r.problem, "problem_label": r.get_problem_display() if r.problem else "",
        "problem_note": r.problem_note, "history": r.history, "alternatives": alternatives,
    }


def _forecast(days: int = 21) -> list[dict]:
    """Ração recorrente de SKU sob demanda com cobrança nos próximos dias: comprar antes para entregar no prazo."""
    from apps.subscriptions.models import Subscription

    today = timezone.localdate()
    subs = (Subscription.objects.filter(kind=Subscription.Kind.FOOD, status="active", sku__supply_mode=SupplyMode.ON_DEMAND,
                                        next_billing_date__isnull=False, next_billing_date__lte=today + timedelta(days=days))
            .select_related("sku__product", "user").prefetch_related("sku__supplier_links__supplier"))
    out = []
    for s in subs:
        offer = s.sku.supply_offer()
        lead = offer.lead_time_days if offer else None
        buy_by = None
        if lead is not None:
            d, back = s.next_billing_date, 0
            while back < lead:
                d -= timedelta(days=1)
                if d.weekday() < 5:
                    back += 1
            buy_by = d
        out.append({"subscription": s.number, "customer": s.user.full_name or s.user.email, "sku": s.sku.code,
                    "product": s.sku.display_name, "quantity": s.quantity, "next_billing_date": s.next_billing_date,
                    "supplier": offer.supplier.display_name if offer else "", "lead_time_label": offer.lead_time_label if offer else "",
                    "buy_by": buy_by, "physical_free": s.sku.available_quantity()})
    return sorted(out, key=lambda r: (r["buy_by"] or r["next_billing_date"]))


@api_view(["GET"])
def supply_list(request):
    require_role(request.user, *VIEW)
    show = has_role(request.user, *COMMERCIAL)
    qs = (SupplyRequest.objects.select_related("sku__product", "supplier", "order__user", "food_cycle__subscription__user")
          .prefetch_related(Prefetch("sku__supplier_links", queryset=SupplierProductLink.objects.select_related("supplier"))))
    status = request.query_params.get("status") or "open"
    if status == "open":
        qs = qs.filter(status__in=SupplyRequest.OPEN + (SupplyRequest.Status.RECEIVED,))
    elif status != "all":
        qs = qs.filter(status=status)
    rows = [_req_dict(r, show) for r in qs.order_by("sold_at", "id")[:500]]
    if request.query_params.get("late") == "1":
        rows = [r for r in rows if r["late"]]
    groups: dict[str, dict] = {}
    for r in rows:
        if r["status"] not in ("awaiting_purchase",):
            continue
        g = groups.setdefault(r["supplier"] or "Sem fornecedor", {"supplier": r["supplier"] or "Sem fornecedor",
                                                                  "items": 0, "units": 0, "cost_cents": 0, "ids": []})
        g["items"] += 1
        g["units"] += r["pending_quantity"]
        g["cost_cents"] += (r["expected_unit_cost_cents"] or 0) * r["pending_quantity"]
        g["ids"].append(r["id"])
    return Response({"requests": rows, "by_supplier": list(groups.values()), "forecast": _forecast(),
                     "can_act": has_role(request.user, *SUPPLY), "show_cost": show})


@api_view(["POST"])
def supply_action(request, pk: int, verb: str):
    require_role(request.user, *SUPPLY)
    req = get_object_or_404(SupplyRequest, pk=pk)
    d = request.data
    if verb == "request":
        on_demand.mark_requested(req, actor=request.user, supplier_order_ref=d.get("supplier_order_ref", ""),
                                 expected_at=parse_date(d.get("expected_at") or "") if d.get("expected_at") else None,
                                 note=d.get("note", ""))
    elif verb == "receive":
        cost = d.get("unit_cost_cents")
        on_demand.receive(req, actor=request.user, quantity=d.get("quantity", 0), rejected=d.get("rejected", 0),
                          reject_reason=(d.get("reject_reason") or "").strip(),
                          unit_cost_cents=on_demand._int_or_none(cost, "Custo real"),
                          invoice_ref=d.get("invoice_ref", ""), lot_code=(d.get("lot_code") or "").strip(),
                          expires_on=parse_date(d.get("expires_on") or "") if d.get("expires_on") else None,
                          release_now=bool(d.get("release_now", True)), key=str(d.get("key") or ""))
    elif verb == "release":
        on_demand.release(req, actor=request.user)
    elif verb == "problem":
        on_demand.report_problem(req, actor=request.user, problem=d.get("problem", ""), note=d.get("note", ""),
                                 suspend_sales=bool(d.get("suspend_sales")))
    elif verb == "switch":
        on_demand.switch_supplier(req, actor=request.user, link_id=d.get("link_id"))
    elif verb == "cancel":
        reason = (d.get("reason") or "").strip()
        if not reason:
            raise DomainError("Informe o motivo.")
        on_demand.cancel(req, actor=request.user, reason=reason)
    else:
        raise DomainError("Ação desconhecida.")
    req.refresh_from_db()
    return Response(_req_dict(req, has_role(request.user, *COMMERCIAL)))


@api_view(["POST"])
def supply_bulk_request(request):
    """Compra consolidada: marca vários itens do mesmo fornecedor como pedidos com a mesma referência."""
    require_role(request.user, *SUPPLY)
    ids = request.data.get("ids") or []
    reqs = list(SupplyRequest.objects.filter(pk__in=ids))
    suppliers = {r.supplier_id for r in reqs}
    if len(suppliers) > 1:
        raise DomainError("Agrupe só itens do mesmo fornecedor.")
    expected = parse_date(request.data.get("expected_at") or "") if request.data.get("expected_at") else None
    for r in reqs:
        on_demand.mark_requested(r, actor=request.user, supplier_order_ref=request.data.get("supplier_order_ref", ""),
                                 expected_at=expected, note="Compra consolidada")
    return Response({"updated": len(reqs)})
