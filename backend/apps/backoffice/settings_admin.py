"""Configurações, alertas, auditoria, integrações, categorias, frete e vagas do box no painel de gestão.

Fase 4 da migração do /painel/ para o /admin.
"""
from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.catalog.models import SKU, Category, Tag, category_options
from apps.plans.models import Plan
from apps.core.exceptions import DomainError
from apps.catalog.member_pricing import SETTING_KEY as MEMBER_DISCOUNT_KEY
from apps.core.models import AuditLog, OperationalAlert, OperationalSetting
from apps.core.services import DEFAULT_SETTINGS, Roles, audit, get_setting, has_role, require_role

CONFIG_EDIT = (Roles.GESTOR,)
TRACKING_KEY = "conversion_tracking_enabled"
CATALOG_EDIT = (Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR)


def _name(user) -> str:
    return (user.full_name or user.email) if user else "Sistema"


# ---------------------------------------------------------------- parâmetros operacionais


@api_view(["GET"])
def settings_list(request):
    require_role(request.user, *Roles.ALL)
    stored = {s.key: s for s in OperationalSetting.objects.all()}
    # O desconto fixo de membro tem tela própria: mudar por aqui não refaria os preços.
    # A medição de conversões liga e desliga junto do Pixel, em Marketing › Campanhas › Meta Ads.
    keys = [k for k in DEFAULT_SETTINGS if k != TRACKING_KEY]
    keys += [k for k in stored if k not in DEFAULT_SETTINGS and k != MEMBER_DISCOUNT_KEY]
    rows = []
    for key in keys:
        default, description = DEFAULT_SETTINGS.get(key, (None, ""))
        s = stored.get(key)
        rows.append({"key": key, "value": s.value if s else default, "default": default,
                     "description": description or (s.description if s else ""),  # texto do código é o atual
                     "customized": s is not None, "updated_at": s.updated_at if s else None,
                     "type": type(default if default is not None else (s.value if s else "")).__name__})
    return Response({"settings": rows, "can_edit": has_role(request.user, *CONFIG_EDIT)})


@api_view(["PATCH"])
def setting_detail(request, key: str):
    require_role(request.user, *CONFIG_EDIT)
    if "value" not in request.data:
        raise DomainError("Informe o valor.")
    value = request.data["value"]
    default = DEFAULT_SETTINGS.get(key, (None, ""))[0]
    current = OperationalSetting.objects.filter(key=key).first()
    if key == MEMBER_DISCOUNT_KEY:
        raise DomainError("Mude o desconto de membro em Financeiro › Preço dos produtos.")
    if key == TRACKING_KEY:
        raise DomainError("Mude em Marketing › Campanhas › Meta Ads.")
    if default is None and current is None:
        raise DomainError("Parâmetro desconhecido.")
    ref = default if default is not None else current.value
    # o tipo do valor precisa casar com o padrão (número, sim/não, lista)
    if isinstance(ref, bool):
        ok = isinstance(value, bool)
    elif isinstance(ref, (int, float)):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
        if ok and isinstance(ref, int) and not isinstance(ref, bool):
            ok = float(value).is_integer()
            value = int(value) if ok else value
    elif isinstance(ref, list):
        ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
    else:
        ok = isinstance(value, str)
    if not ok:
        raise DomainError("Valor em formato inválido para este parâmetro.")
    from apps.payments import methods

    pair = methods.scope_of_setting(key)
    if pair and value is False:
        scope, billing = pair
        others = [b for b in methods.allowed(scope) if b != billing]
        if not others:
            raise DomainError(f"{methods.SCOPE_NAME[scope]} precisa ficar ao menos um meio de pagamento ligado.",
                              code="last_payment_method")
    obj, _ = OperationalSetting.objects.update_or_create(
        key=key, defaults={"value": value, "description": DEFAULT_SETTINGS.get(key, (None, ""))[1] or (current.description if current else "")})
    audit(request.user, "setting_changed", obj, changes={"value": value})
    return Response({"key": key, "value": obj.value})


# ---------------------------------------------------------------- alertas


def _alert_row(a: OperationalAlert) -> dict:
    return {"id": a.pk, "kind": a.kind, "kind_label": a.get_kind_display(), "status": a.status,
            "status_label": a.get_status_display(), "title": a.title, "detail": a.detail,
            "object_type": a.object_type, "object_id": a.object_id,
            "assigned_to": a.assigned_to_id, "assigned_name": _name(a.assigned_to) if a.assigned_to_id else None,
            "due_at": a.due_at, "resolution": a.resolution, "created_at": a.created_at, "updated_at": a.updated_at}


@api_view(["GET"])
def alerts_admin(request):
    require_role(request.user, *Roles.ALL)
    from django.contrib.auth import get_user_model

    qs = OperationalAlert.objects.select_related("assigned_to").order_by("-created_at")
    status = request.query_params.get("status") or "open"
    if status == "open":
        qs = qs.exclude(status=OperationalAlert.Status.RESOLVED)
    elif status != "all":
        qs = qs.filter(status=status)
    if request.query_params.get("kind"):
        qs = qs.filter(kind=request.query_params["kind"])
    team = get_user_model().objects.filter(Q(is_superuser=True) | Q(groups__name__in=Roles.ALL), is_active=True).distinct()
    return Response({"alerts": [_alert_row(a) for a in qs[:300]],
                     "kinds": [{"value": v, "label": label} for v, label in OperationalAlert.Kind.choices],
                     "statuses": [{"value": v, "label": label} for v, label in OperationalAlert.Status.choices],
                     "team": [{"id": u.pk, "name": _name(u)} for u in team.order_by("full_name")]})


class AlertEdit(serializers.Serializer):
    status = serializers.ChoiceField(choices=OperationalAlert.Status.choices, required=False)
    assigned_to = serializers.IntegerField(required=False, allow_null=True)
    resolution = serializers.CharField(required=False, allow_blank=True)


@api_view(["PATCH"])
def alert_detail(request, pk: int):
    require_role(request.user, *Roles.ALL)
    a = get_object_or_404(OperationalAlert, pk=pk)
    data = AlertEdit(data=request.data, partial=True)
    data.is_valid(raise_exception=True)
    v = data.validated_data
    if v.get("status") == OperationalAlert.Status.RESOLVED and not (v.get("resolution", a.resolution) or "").strip():
        raise DomainError("Registre a solução antes de resolver o alerta.")
    fields = []
    for k in ("status", "resolution"):
        if k in v:
            setattr(a, k, v[k].strip() if isinstance(v[k], str) else v[k])
            fields.append(k)
    if "assigned_to" in v:
        a.assigned_to_id = v["assigned_to"] or None
        fields.append("assigned_to")
    if fields:
        a.save(update_fields=[*fields, "updated_at"])
        audit(request.user, "alert_updated", a, reason=a.resolution, changes={"status": a.status})
    a = OperationalAlert.objects.select_related("assigned_to").get(pk=a.pk)
    return Response(_alert_row(a))


# ---------------------------------------------------------------- auditoria


@api_view(["GET"])
def audit_log(request):
    require_role(request.user, Roles.GESTOR, Roles.FINANCEIRO)
    qs = AuditLog.objects.select_related("actor").order_by("-created_at")
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(action__icontains=q) | Q(object_repr__icontains=q) | Q(reason__icontains=q)
                       | Q(actor__email__icontains=q) | Q(actor__full_name__icontains=q) | Q(object_id=q))
    if request.query_params.get("action"):
        qs = qs.filter(action=request.query_params["action"])
    page = max(1, int(request.query_params.get("page") or 1))
    total = qs.count()
    rows = qs[(page - 1) * 100: page * 100]
    return Response({"total": total, "page": page, "pages": max(1, (total + 99) // 100),
                     "actions": sorted(AuditLog.objects.values_list("action", flat=True).distinct()),
                     "entries": [{"id": e.pk, "created_at": e.created_at, "actor": _name(e.actor), "action": e.action,
                                  "object_type": e.object_type, "object_id": e.object_id, "object_repr": e.object_repr,
                                  "reason": e.reason, "changes": e.changes} for e in rows]})


# ---------------------------------------------------------------- integrações


@api_view(["GET"])
def integrations(request):
    require_role(request.user, Roles.GESTOR, Roles.FINANCEIRO)
    from apps.notifications.models import OutboundEmail
    from apps.notifications.services import provider_name
    from apps.payments.models import PaymentEvent

    last_event = PaymentEvent.objects.order_by("-received_at").first()
    since = timezone.now() - timezone.timedelta(days=7)
    if settings.PAYMENTS_FAKE_MODE:
        asaas_mode, asaas_label = "fake", "Simulado (sem chave do Asaas)"
    elif settings.ASAAS_ENV == "production":
        asaas_mode, asaas_label = "production", "Produção (cobranças reais)"
    else:
        asaas_mode, asaas_label = "sandbox", "Sandbox (teste, sem dinheiro real)"
    email = OutboundEmail.objects
    last_sent = email.filter(status="sent").exclude(sent_at=None).order_by("-sent_at").first()
    return Response({
        "asaas": {"mode": asaas_mode, "label": asaas_label, "base_url": settings.ASAAS_BASE_URL,
                  "webhook_token_set": bool(settings.ASAAS_WEBHOOK_TOKEN),
                  "webhook_url": "/api/v1/payments/asaas/webhook/",
                  "last_event_at": last_event.received_at if last_event else None,
                  "last_event_type": last_event.event_type if last_event else None,
                  "events_7d": PaymentEvent.objects.filter(received_at__gte=since).count(),
                  "errors": PaymentEvent.objects.exclude(error="").count()},
        "email": {"provider": provider_name(), "from": getattr(settings, "DEFAULT_FROM_EMAIL", ""),
                  "reply_to": "por assunto (Configurações › E-mails de contato)",
                  "sent_7d": email.filter(status="sent", created_at__gte=since).count(),
                  "failed_7d": email.filter(status="failed", created_at__gte=since).count(),
                  "pending": email.filter(status="pending").count(),
                  "last_sent_at": last_sent.sent_at if last_sent else None},
        "app": {"debug": settings.DEBUG, "site_url": getattr(settings, "SITE_URL", "")},
    })


# ---------------------------------------------------------------- categorias, departamentos e atributos


class CategoryInput(serializers.Serializer):
    """Categoria única (14/12/2026): menu da loja, boxes, precificação e NF-e num cadastro só."""

    name = serializers.CharField(max_length=80)
    description = serializers.CharField(max_length=255, required=False, allow_blank=True)
    parent = serializers.IntegerField(required=False, allow_null=True)
    show_in_store = serializers.BooleanField(required=False)
    sort = serializers.IntegerField(min_value=0, required=False)
    box_ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    shared_between_boxes = serializers.BooleanField(required=False)
    margin_target_bp = serializers.IntegerField(min_value=0, max_value=9999, required=False, allow_null=True)
    margin_min_bp = serializers.IntegerField(min_value=0, max_value=9999, required=False, allow_null=True)
    # Compras via NF-e: desconto de assinante sugerido (D5) e prefixo do código do SKU (D8).
    member_discount_bp = serializers.IntegerField(min_value=0, max_value=9000, required=False, allow_null=True)
    sku_prefix = serializers.RegexField(r"^[A-Za-z]{0,4}$", required=False, allow_blank=True,
                                        error_messages={"invalid": "Prefixo com até 4 letras."})

    def validate_sku_prefix(self, value):
        return (value or "").upper()

    def validate(self, attrs):
        t, m = attrs.get("margin_target_bp"), attrs.get("margin_min_bp")
        if t is not None and m is not None and m > t:
            raise serializers.ValidationError("A margem mínima não pode passar da meta.")
        return attrs


class TagInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    kind = serializers.ChoiceField(choices=Tag.Kind.choices)


def _unique_slug(model, name: str, exclude_pk=None, field="slug") -> str:
    base = slugify(name)[:45] or "item"
    slug, n = base, 2
    while model.objects.filter(**{field: slug}).exclude(pk=exclude_pk).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


def _category_rows() -> list[dict]:
    cats = {c.pk: c for c in Category.objects.filter(is_archived=False).select_related("parent")
            .prefetch_related("box_plans", "parent__box_plans").annotate(n=Count("products"))}
    rows = []
    for o in category_options():
        c = cats[o["id"]]
        own = list(c.box_plans.all())
        rows.append({
            "id": c.pk, "name": c.name, "path": c.path, "slug": c.slug, "parent": c.parent_id,
            "description": c.description, "show_in_store": c.show_in_store, "in_store": c.visible_in_store,
            "sort": c.sort, "shared_between_boxes": c.shared_between_boxes,
            "box_ids": [p.pk for p in own], "boxes": o["boxes"], "boxes_inherited": not own and bool(o["boxes"]),
            "margin_target_bp": c.margin_target_bp, "margin_min_bp": c.margin_min_bp,
            "member_discount_bp": c.member_discount_bp, "sku_prefix": c.sku_prefix,
            "inherited": {f: c.parent.effective(f) if c.parent_id else None
                          for f in ("margin_target_bp", "margin_min_bp", "member_discount_bp", "sku_prefix")},
            "products": c.n,
        })
    return rows


def _review_rows() -> list[dict]:
    """Produtos que a categoria única pôs numa categoria automática ou que mudaram de box (até alguém revisar)."""
    from apps.catalog.models import Product
    from apps.catalog.unify import REVIEW_KEY

    rows = get_setting(REVIEW_KEY, []) or []
    current = {p.pk: p for p in Product.objects.filter(pk__in=[r["product_id"] for r in rows]).select_related(
        "category__parent")}
    return [{**r, "now": current[r["product_id"]].category.path} for r in rows if r["product_id"] in current]


def _taxonomy_payload(user) -> dict:
    return {
        "can_edit": has_role(user, *CATALOG_EDIT),
        "categories": _category_rows(),
        "review": _review_rows(),
        "plans": [{"id": p.pk, "name": p.name} for p in Plan.objects.order_by("sort")],
        "tags": [{"id": t.pk, "name": t.name, "code": t.code, "kind": t.kind, "kind_label": t.get_kind_display()}
                 for t in Tag.objects.order_by("kind", "name")],
        "tag_kinds": [{"value": v, "label": label} for v, label in Tag.Kind.choices],
    }


@api_view(["GET"])
def taxonomy(request):
    require_role(request.user, *Roles.ALL)
    return Response(_taxonomy_payload(request.user))


def _delete_taxonomy(obj, actor, kind: str) -> None:
    """Exclui categoria/atributo sem uso. Com uso, explica o que precisa mudar antes (nada é movido sozinho)."""
    from django.db.models.deletion import ProtectedError, RestrictedError

    from apps.plans.models import CompositionLine, CompositionVersion

    if isinstance(obj, Category):
        if obj.children.filter(is_archived=False).exists():
            raise DomainError("Este departamento tem subcategorias. Exclua ou mova as subcategorias antes.")
        names = list(obj.products.order_by("name").values_list("name", flat=True)[:6])
        if names:
            total = obj.products.count()
            raise DomainError(f"{total} produto(s) usam esta categoria ({', '.join(names)}{'…' if total > 6 else ''}). "
                              "Troque a categoria deles em Produtos (ou exclua os de teste) e tente de novo.")
        boxes = [p.name for p in obj.box_plans.all()]
        live = (CompositionLine.objects.filter(Q(category=obj) | Q(eligible_categories=obj))
                .exclude(composition__status=CompositionVersion.Status.ARCHIVED)
                .select_related("composition__plan").distinct())
        boxes += [f"{line.composition.plan.name} (vaga {line.label})" for line in live]
        if boxes:
            raise DomainError("Esta categoria está nos boxes: " + ", ".join(sorted(set(boxes)))
                              + ". Tire-a das vagas do box antes de excluir.")
    try:
        with transaction.atomic():
            audit(actor, f"{kind}_deleted", obj, changes={"name": obj.name})
            obj.delete()
    except (ProtectedError, RestrictedError):
        raise DomainError("Está em uso em boxes montados ou composições antigas, então não pode ser excluída. "
                          "Se não usar mais, tire os boxes e desmarque \"Exibir na loja\".")


@api_view(["POST", "PATCH", "DELETE"])
def taxonomy_item(request, kind: str, pk: int | None = None):
    require_role(request.user, *CATALOG_EDIT)
    if kind == "kit-category":  # nome antigo
        kind = "category"
    model, ser = {"category": (Category, CategoryInput), "tag": (Tag, TagInput)}.get(kind, (None, None))
    if model is None:
        raise DomainError("Tipo desconhecido.")
    obj = get_object_or_404(model, pk=pk) if pk else None
    if request.method == "DELETE":
        if obj is None:
            raise DomainError("Escolha o item.")
        _delete_taxonomy(obj, request.user, kind)
        return Response(_taxonomy_payload(request.user))
    data = ser(data=request.data, partial=obj is not None)
    data.is_valid(raise_exception=True)
    v = dict(data.validated_data)
    box_ids = v.pop("box_ids", None)
    if "name" in v:
        v["name"] = v["name"].strip()
        if not v["name"]:
            raise DomainError("Informe o nome.")
    if model is Category and "parent" in v:
        parent = v.pop("parent")
        if parent:
            p = get_object_or_404(Category, pk=parent, is_archived=False)
            if p.parent_id or (obj and p.pk == obj.pk):
                raise DomainError("A subcategoria precisa ficar dentro de um departamento (primeiro nível).")
            if obj and obj.children.filter(is_archived=False).exists():
                raise DomainError("Este departamento tem subcategorias e não pode virar subcategoria.")
            if obj is None or obj.parent_id != parent:
                v["sort"] = v.get("sort", (p.children.aggregate(m=Max("sort"))["m"] or p.sort) + 1)
        v["parent_id"] = parent or None
    if obj is None:
        if model is Tag:
            v["code"] = _unique_slug(Tag, v["name"], field="code")
        else:
            v["slug"] = _unique_slug(model, v["name"])
        obj = model.objects.create(**v)
        audit(request.user, f"{kind}_created", obj, changes={"name": obj.name})
    else:
        for k, val in v.items():
            setattr(obj, k, val)
        obj.save()
        audit(request.user, f"{kind}_updated", obj, changes={k: str(val) for k, val in v.items()})
    if model is Category and box_ids is not None:
        _set_category_boxes(obj, box_ids, request.user)
    return Response(_taxonomy_payload(request.user))


def _set_category_boxes(cat: Category, box_ids: list[int], actor) -> None:
    """Em quais boxes a categoria pode entrar (categorias elegíveis de cada box). Vazio = herda do departamento."""
    if cat.is_kit_category != bool(box_ids):
        cat.is_kit_category = bool(box_ids)
        cat.save(update_fields=["is_kit_category", "updated_at"])
    if len(set(box_ids)) > 1 and not cat.shared_between_boxes:
        cat.shared_between_boxes = True
        cat.save(update_fields=["shared_between_boxes", "updated_at"])
    before = sorted(cat.box_plans.values_list("pk", flat=True))
    for plan in Plan.objects.all():
        if plan.pk in box_ids:
            plan.eligible_categories.add(cat)
        else:
            plan.eligible_categories.remove(cat)
    after = sorted(cat.box_plans.values_list("pk", flat=True))
    if before != after:
        audit(actor, "kit-category_boxes", cat, changes={"antes": before, "depois": after})


# ---------------------------------------------------------------- regras de frete grátis

FREE_SHIPPING_EDIT = (Roles.GESTOR, Roles.FINANCEIRO)


class FreeShippingRuleInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    is_active = serializers.BooleanField(required=False)
    max_quote_cents = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    min_merchandise_cents = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    options = serializers.ChoiceField(choices=["all", "cheapest"], required=False)
    audience = serializers.ChoiceField(choices=["all", "members"], required=False)
    cep_start = serializers.RegexField(r"^(\d{8})?$", required=False, allow_blank=True)
    cep_end = serializers.RegexField(r"^(\d{8})?$", required=False, allow_blank=True)
    starts_on = serializers.DateField(required=False, allow_null=True)
    ends_on = serializers.DateField(required=False, allow_null=True)


def _check_rule(rule) -> None:
    if bool(rule.cep_start) != bool(rule.cep_end):
        raise DomainError("Preencha o CEP inicial e o final, ou deixe os dois vazios.")
    if rule.cep_start and rule.cep_start > rule.cep_end:
        raise DomainError("O CEP inicial precisa ser menor ou igual ao final.")
    if rule.starts_on and rule.ends_on and rule.starts_on > rule.ends_on:
        raise DomainError("A data final precisa ser igual ou depois da inicial.")
    if rule.max_quote_cents is None and not rule.min_merchandise_cents and not rule.cep_start \
            and rule.audience == "all":
        raise DomainError("Defina pelo menos uma condição (valor do frete, valor do pedido, CEP ou só membros). "
                          "Sem condição, todo frete da loja sairia grátis.")


def _free_shipping_payload(user) -> dict:
    from django.db.models import Count, F, Sum

    from apps.orders.models import FreeShippingRule, Order

    since = timezone.now() - timezone.timedelta(days=30)
    usage = {row["free_shipping_rule"]: row for row in (
        Order.objects.filter(paid_at__gte=since).exclude(free_shipping_rule="")
        .values("free_shipping_rule").annotate(orders=Count("id"), absorbed=Sum(F("shipping_quoted_cents") - F("shipping_cents"))))}
    today = timezone.localdate()
    rules = []
    for r in FreeShippingRule.objects.all():
        u = usage.get(r.name, {})
        rules.append({"id": r.pk, "name": r.name, "is_active": r.is_active, "max_quote_cents": r.max_quote_cents,
                      "min_merchandise_cents": r.min_merchandise_cents, "options": r.options, "audience": r.audience,
                      "cep_start": r.cep_start, "cep_end": r.cep_end, "starts_on": r.starts_on, "ends_on": r.ends_on,
                      "summary": r.describe(), "in_effect": r.is_active and r.in_period(today),
                      "orders_30d": u.get("orders", 0), "absorbed_30d_cents": u.get("absorbed") or 0})
    return {"rules": rules, "can_edit": has_role(user, *FREE_SHIPPING_EDIT)}


@api_view(["GET", "POST"])
def free_shipping_rules(request):
    from apps.orders.models import FreeShippingRule

    require_role(request.user, *Roles.ALL)
    if request.method == "POST":
        require_role(request.user, *FREE_SHIPPING_EDIT)
        data = FreeShippingRuleInput(data=request.data)
        data.is_valid(raise_exception=True)
        rule = FreeShippingRule(**data.validated_data)
        _check_rule(rule)
        rule.save()
        audit(request.user, "free_shipping_rule_created", rule, changes={"name": rule.name, "summary": rule.describe()})
    return Response(_free_shipping_payload(request.user))


@api_view(["PATCH", "DELETE"])
def free_shipping_rule_detail(request, pk: int):
    from apps.orders.models import FreeShippingRule

    require_role(request.user, *FREE_SHIPPING_EDIT)
    rule = get_object_or_404(FreeShippingRule, pk=pk)
    if request.method == "DELETE":
        audit(request.user, "free_shipping_rule_deleted", rule, changes={"name": rule.name, "summary": rule.describe()})
        rule.delete()
        return Response(_free_shipping_payload(request.user))
    data = FreeShippingRuleInput(data=request.data, partial=True)
    data.is_valid(raise_exception=True)
    for k, val in data.validated_data.items():
        setattr(rule, k, val)
    _check_rule(rule)
    rule.save()
    audit(request.user, "free_shipping_rule_updated", rule, changes={k: str(v) for k, v in data.validated_data.items()})
    return Response(_free_shipping_payload(request.user))


# ---------------------------------------------------------------- vagas da composição do box


def _composition_payload(comp) -> dict:
    from apps.plans import services

    errors, warnings = services.validate_composition(comp)
    return {"id": comp.pk, "plan": comp.plan.name, "version": comp.version, "status": comp.status,
            "status_label": comp.get_status_display(), "editable": comp.status == "draft",
            "lines": [{"id": line.pk, "label": line.label, "quantity": line.quantity,
                       "counts_toward_total": line.counts_toward_total, "sort": line.sort,
                       "categories": [c.pk for c in line.categories()],
                       "products": sorted(line.skus.values_list("pk", flat=True))} for line in comp.lines.order_by("sort", "pk")],
            "total": comp.total_items, "errors": errors, "warnings": warnings,
            # Categorias com box (próprio ou herdado do departamento), em ordem de árvore.
            "kit_categories": [{"id": c["id"], "name": c["name"], "boxes": c["boxes"]}
                               for c in category_options(with_boxes_only=True)]}


class SlotInput(serializers.Serializer):
    label = serializers.CharField(max_length=120)
    quantity = serializers.IntegerField(min_value=1, max_value=50)
    counts_toward_total = serializers.BooleanField(default=True)
    categories = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)
    products = serializers.ListField(child=serializers.IntegerField(), required=False, default=list)


@api_view(["GET", "PUT"])
def composition_slots(request, pk: int):
    from apps.plans.models import CompositionLine, CompositionVersion

    require_role(request.user, Roles.GESTOR, Roles.CURADOR)
    comp = get_object_or_404(CompositionVersion.objects.select_related("plan"), pk=pk)
    if request.method == "PUT":
        if comp.status != CompositionVersion.Status.DRAFT:
            raise DomainError("Só rascunhos podem ser editados. Crie um rascunho a partir da versão vigente.")
        slots = SlotInput(data=request.data.get("lines") or [], many=True)
        slots.is_valid(raise_exception=True)
        valid = {c["id"] for c in category_options(with_boxes_only=True)}
        with transaction.atomic():
            # Orçamento e distribuição planejada seguem a vaga de mesmo nome.
            kept = {line.label.strip(): (line.budget_cents, line.planned_units) for line in comp.lines.all()}
            comp.lines.all().delete()
            for i, s in enumerate(slots.validated_data):
                cats = [c for c in s["categories"] if c in valid]
                if not cats:
                    raise DomainError(f"A vaga “{s['label']}” precisa de ao menos uma categoria de kit.")
                line = CompositionLine.objects.create(composition=comp, label=s["label"].strip(), quantity=s["quantity"],
                                                      counts_toward_total=s["counts_toward_total"], sort=(i + 1) * 10,
                                                      category_id=cats[0] if len(cats) == 1 else None,
                                                      budget_cents=kept.get(s["label"].strip(), (None, {}))[0],
                                                      planned_units=kept.get(s["label"].strip(), (None, {}))[1] or {})
                if len(cats) > 1:
                    line.eligible_categories.set(cats)
                if s["products"]:
                    # Mantém a seleção do estoque que ainda cabe nas categorias da vaga.
                    line.skus.set(SKU.objects.filter(pk__in=s["products"], product__category_id__in=Category.expand_ids(cats)))
        audit(request.user, "composition_slots_updated", comp, changes={"slots": len(slots.validated_data)})
        comp.refresh_from_db()
    return Response(_composition_payload(comp))


@api_view(["GET", "PUT", "POST"])
def composition_stock(request, pk: int):
    """Montar o box com o estoque: produtos de cada vaga com saldo, custo e quantos boxes dá para montar, e o painel
    financeiro da composição (orçamento, visões estimada e planejada, faixa de preço e matriz).

    PUT grava a escolha de produtos, o orçamento por vaga e a distribuição planejada (cada um com o seu papel).
    POST só recalcula com a edição em curso (nada é gravado)."""
    from apps.plans import box_stock
    from apps.plans.models import CompositionVersion

    from .box_composition import composition_panel

    require_role(request.user, Roles.GESTOR, Roles.CURADOR, Roles.FINANCEIRO, Roles.OPERACAO)
    comp = get_object_or_404(CompositionVersion.objects.select_related("plan"), pk=pk)
    body = request.data if request.method in ("PUT", "POST") else {}
    for key in ("choices", "budgets", "planned"):
        if body.get(key) is not None and not isinstance(body.get(key), dict):
            raise DomainError("Envie os dados por vaga.")
    if request.method == "PUT":
        if body.get("choices") is not None:
            require_role(request.user, Roles.GESTOR, Roles.CURADOR)
            box_stock.set_chosen_products(comp, body["choices"], request.user)
        if body.get("budgets") is not None or body.get("planned") is not None:
            box_stock.save_finance_inputs(comp, budgets=body.get("budgets"), planned=body.get("planned"),
                                          actor=request.user)
        if all(body.get(k) is None for k in ("choices", "budgets", "planned")):
            raise DomainError("Nada para salvar.")
        data = box_stock.composition_stock(comp)
    elif request.method == "POST":
        data = box_stock.composition_stock(comp, choices=body.get("choices"), planned=body.get("planned"),
                                           budgets=body.get("budgets"))
        data["preview"] = True
    else:
        data = box_stock.composition_stock(comp)
    months = body.get("commitment_months") or request.query_params.get("commitment_months")
    data["finance"] = composition_panel(comp.plan, data, commitment_months=int(months) if months else None)
    if data["fill"]:
        data["fill"].pop("picks")
    not_archived = comp.status != "archived"
    data["can_edit"] = has_role(request.user, Roles.GESTOR, Roles.CURADOR) and not_archived
    data["can_edit_budget"] = has_role(request.user, Roles.GESTOR, Roles.FINANCEIRO) and not_archived
    return Response(data)


# ---------------------------------------------------------------- e-mails de contato por departamento


@api_view(["GET", "PATCH"])
def contacts(request):
    """Endereço de cada departamento e para onde vai a resposta de cada aviso automático."""
    from apps.core import contacts as directory
    from apps.core.models import ContactDirectory

    require_role(request.user, *Roles.ALL)
    row = ContactDirectory.current()
    if request.method == "PATCH":
        require_role(request.user, *CONFIG_EDIT)
        new_emails, new_reply = directory.clean(request.data)
        before = {"emails": row.emails, "reply_to": row.reply_to}
        if "emails" in request.data:
            row.emails = new_emails
        if "reply_to" in request.data:
            row.reply_to = new_reply
        row.updated_by = request.user
        row.save()
        audit(request.user, "contacts_changed", row, changes={"antes": before,
                                                              "depois": {"emails": row.emails, "reply_to": row.reply_to}})
        row = ContactDirectory.objects.select_related("updated_by").get(pk=row.pk)
    return Response({**directory.payload(row), "can_edit": has_role(request.user, *CONFIG_EDIT)})


@api_view(["GET"])
@permission_classes([AllowAny])
def public_contacts(request):
    """Canais de contato mostrados na loja (Ajuda, rodapé, documentos)."""
    from apps.core import contacts as directory

    return Response({"contacts": directory.public()})


# ---------------------------------------------------------------- dia de receber


@api_view(["GET", "PATCH"])
def delivery_days(request):
    """Dia de receber: dias liberados, prazos de preparo, simulação e agenda de despachos.

    PATCH aceita {enabled, days, prep_days_kit, prep_days_food, payment_buffer_days, change_min_days}.
    """
    from datetime import date

    from apps.subscriptions import delivery_day as dd
    from apps.subscriptions.models import Subscription

    require_role(request.user, *Roles.ALL)
    if request.method == "PATCH":
        require_role(request.user, *CONFIG_EDIT)
        data = request.data
        updates = {}
        if "enabled" in data:
            if not isinstance(data["enabled"], bool):
                raise DomainError("Valor inválido para ligar ou desligar.")
            updates["delivery_day_enabled"] = data["enabled"]
        if "days" in data:
            try:
                days = sorted({int(d) for d in data["days"] or []})
            except (TypeError, ValueError):
                raise DomainError("Dias inválidos.")
            if any(d < 1 or d > dd.MAX_DAY for d in days):
                raise DomainError(f"Os dias vão de 1 a {dd.MAX_DAY}: todo mês tem esses dias.")
            if not days and data.get("enabled", get_setting("delivery_day_enabled")):
                raise DomainError("Libere ao menos um dia, ou desligue o dia de receber.")
            updates["delivery_days_allowed"] = days
        for field, key, top in (("prep_days_kit", "delivery_prep_days_kit", 15),
                                ("prep_days_food", "delivery_prep_days_food", 15),
                                ("payment_buffer_days", "delivery_payment_buffer_days", 15),
                                ("change_min_days", "delivery_change_min_days", 20),
                                ("min_days_after_purchase", "delivery_min_days_after_purchase", 27)):
            if field in data:
                try:
                    value = int(data[field])
                except (TypeError, ValueError):
                    raise DomainError("Informe um número de dias.")
                if value < 0 or value > top:
                    raise DomainError(f"Use de 0 a {top} dias.")
                updates[key] = value
        with transaction.atomic():
            for key, value in updates.items():
                obj, _ = OperationalSetting.objects.update_or_create(
                    key=key, defaults={"value": value, "description": DEFAULT_SETTINGS[key][1]})
                audit(request.user, "setting_changed", obj, changes={"value": value})
    cfg = dd.config()
    transit = int(request.query_params.get("frete") or dd.reserve_transit_days())
    today = date.today()
    simulation = {kind: dd.options(kind, transit, today=today)["days"] for kind in (Subscription.Kind.KIT, Subscription.Kind.FOOD)}
    return Response({
        **cfg, "max_day": dd.MAX_DAY, "can_edit": has_role(request.user, *CONFIG_EDIT),
        "transit_days": transit, "reserve_transit_days": dd.reserve_transit_days(),
        "offsets": {kind: dd.offsets(kind, transit) for kind in (Subscription.Kind.KIT, Subscription.Kind.FOOD)},
        "simulation": simulation, "agenda": dd.agenda(), "today": today,
        "days_today": dd.days_for_purchase(today),
    })
