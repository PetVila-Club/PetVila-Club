"""Categoria única (14/12/2026, pedido do Felipe): o menu da loja vira a árvore de Category e manda em tudo.

Antes havia duas estruturas: Category (“categoria de curadoria e box”: vagas dos boxes, margens, prefixo do SKU,
NF-e) e StoreCategory (“categoria na loja”: menu, banners, ração recorrente). O produto precisava das duas para
aparecer direito na loja. Agora a árvore Departamento › Subcategoria é a de Category, com os mesmos endereços do menu.

O que `unify_categories` faz (idempotente, nada é apagado):
1. Copia cada departamento/subcategoria do menu para Category com o mesmo slug (reaproveita a Category que já tiver
   esse slug, como Brinquedos e Mordedores naturais). “Complementos alimentares” vira subcategoria de Alimentos.
2. Categorias de box que não existem no menu (Mordedores resistentes, Higiene e limpeza, Cuidado e bem-estar…) passam
   regras (margem, desconto de assinante, prefixo), boxes e vagas para as subcategorias equivalentes (KIT_TO_TREE) e
   ficam arquivadas: o histórico de kits e da curadoria continua apontando para elas.
3. Cada produto passa a ter só a categoria da árvore: a subcategoria do menu que ele já tinha; sem ela, a equivalente
   da categoria de box. Produto em que a escolha foi automática entre várias opções, ou cujo box mudou, entra na lista
   “Para revisar” (chave operacional `categorias_revisar`).
4. Itens de NF-e em conferência seguem o mesmo de-para.

Insumos operacionais, Originals e outras categorias fora do menu ficam como departamentos ocultos da loja.
"""

from django.db import transaction

from apps.core.models import OperationalSetting

from .models import Category, Product, StoreCategory
from .store_tree import build_tree

# Categoria de box antiga (slug) -> subcategorias da árvore que ficam com o papel dela. A primeira é o destino
# do produto que não tinha subcategoria no menu.
KIT_TO_TREE = {
    "mordedor-resistente": ["mordedor-borracha", "mordedor-nylon", "mordedor-corda", "mordedor-recheavel"],
    "higiene": ["banho", "higiene-bucal", "higiene-ambiente"],
    "cuidado-bem-estar": ["escovacao", "patas-e-focinho"],
    "snack-natural": ["snacks-naturais"],
    "snack-convencional": ["snacks"],
    "snack-padrao": ["snacks"],
    "racoes": ["racao-seca", "racao-umida"],
    "racao": ["racao-seca"],
    # "Só loja (fora dos kits)": sobra da época sem menu; o menu já tem Store e os departamentos (Felipe, 19/12).
    "loja": ["comedouros"],
}
# Categorias de box que entram na árvore como subcategoria nova: slug -> (departamento, nome, ordem).
KIT_AS_SUBCATEGORY = {
    "complemento-alimentar": ("alimentos", "Complementos alimentares", 16),
}
# Fora do menu, mas seguem valendo (departamentos ocultos da loja).
HIDDEN_ROOTS = ("insumos-operacionais", "originals")

REVIEW_KEY = "categorias_revisar"
DONE_KEY = "categorias_unificadas"
RULE_FIELDS = ("margin_target_bp", "margin_min_bp", "member_discount_bp")


def _boxes(cat: Category | None) -> set[int]:
    if cat is None:
        return set()
    return {p.pk for p in cat.box_plans_effective()}


def _copy_rules(src: Category, dst: Category) -> list[str]:
    changed = []
    for field in (*RULE_FIELDS, "sku_prefix"):
        value = getattr(src, field)
        if value not in (None, "") and getattr(dst, field) in (None, ""):
            setattr(dst, field, value)
            changed.append(field)
    if src.shared_between_boxes and not dst.shared_between_boxes:
        dst.shared_between_boxes = True
        changed.append("shared_between_boxes")
    return changed


@transaction.atomic
def unify_categories(*, dry_run: bool = False, force: bool = False) -> dict:
    """Roda uma vez (marca `categorias_unificadas`). Depois disso a árvore é editada no painel e o menu antigo
    (StoreCategory) não serve mais de fonte: rodar de novo com force=True regravaria nomes e produtos a partir dele."""
    from django.utils import timezone

    from apps.plans.models import CompositionLine, Plan

    if not force and not dry_run and OperationalSetting.objects.filter(key=DONE_KEY).exists():
        return {"created": [], "archived": [], "moved_products": 0, "lines_changed": 0, "invoice_items": 0,
                "review": [], "skipped": True}
    from apps.purchasing.models import PurchaseInvoiceItem as InvoiceItem

    if not StoreCategory.objects.exists():
        build_tree(StoreCategory)

    # Boxes de cada produto antes, para apontar quem mudou de box.
    products = list(Product.objects.select_related("category__parent", "store_category")
                    .prefetch_related("category__box_plans", "category__parent__box_plans"))
    boxes_before = {p.pk: _boxes(p.category) for p in products}
    old_category = {p.pk: p.category for p in products}

    # 1. Menu -> árvore de Category (mesmo slug).
    node: dict[int, Category] = {}  # StoreCategory.pk -> Category
    created = []
    roots = list(StoreCategory.objects.filter(parent__isnull=True).order_by("sort", "pk"))
    children = list(StoreCategory.objects.filter(parent__isnull=False).order_by("sort", "pk"))
    for sc in roots + children:
        parent = node[sc.parent_id] if sc.parent_id else None
        cat = Category.objects.filter(slug=sc.slug).first()
        if cat is None:
            cat = Category(slug=sc.slug)
            created.append(sc.slug)
        cat.name, cat.sort, cat.parent = sc.name, sc.sort, parent
        cat.show_in_store, cat.is_archived = sc.is_active, False
        cat.save()
        node[sc.pk] = cat
    tree = {c.slug: c for c in node.values()}

    for slug, (dept_slug, name, sort) in KIT_AS_SUBCATEGORY.items():
        dept = tree.get(dept_slug)
        if dept is None:
            continue
        cat = Category.objects.filter(slug=slug).first() or Category(slug=slug)
        if cat.pk is None:
            created.append(slug)
        cat.parent, cat.name, cat.sort, cat.show_in_store, cat.is_archived = dept, name, sort, True, False
        cat.save()
        tree[slug] = cat

    # 2. Categorias de box fora do menu: regras, boxes e vagas vão para as subcategorias; a antiga é arquivada.
    mapped: dict[int, list[Category]] = {}
    for old_slug, targets in KIT_TO_TREE.items():
        old = Category.objects.filter(slug=old_slug).first()
        dsts = [tree[t] for t in targets if t in tree]
        if old is None or old.slug in tree or not dsts:
            continue
        mapped[old.pk] = dsts
        old_plans = list(old.box_plans.all())
        for dst in dsts:
            fields = _copy_rules(old, dst)
            if fields:
                dst.save(update_fields=[*fields, "updated_at"])
            for plan in old_plans:
                plan.eligible_categories.add(dst)
        for plan in old_plans:
            plan.eligible_categories.remove(old)
        old.is_archived, old.show_in_store, old.is_kit_category, old.shared_between_boxes = True, False, False, False
        old.save(update_fields=["is_archived", "show_in_store", "is_kit_category", "shared_between_boxes",
                                "updated_at"])

    # Vagas dos boxes: categoria arquivada -> subcategorias equivalentes.
    lines_changed = 0
    for line in CompositionLine.objects.select_related("category").prefetch_related("eligible_categories"):
        cats = line.categories()
        new = []
        for c in cats:
            for d in mapped.get(c.pk, [c]):
                if d.pk not in {x.pk for x in new}:
                    new.append(d)
        if [c.pk for c in new] == [c.pk for c in cats] and not (line.category_id and line.category_id in mapped):
            continue
        if line.category_id and line.category_id in mapped:
            if not line.label:
                line.label = line.category.name
            line.category = None
            line.save(update_fields=["label", "category"])
        line.eligible_categories.set(new)
        lines_changed += 1

    # Categorias com box: marca usada nas vagas (listas do painel filtram por ela).
    Category.objects.filter(box_plans__isnull=False, is_archived=False).update(is_kit_category=True)
    Category.objects.filter(box_plans__isnull=True, is_kit_category=True).update(is_kit_category=False)

    # 3. Produtos.
    store_node = {sc_pk: cat for sc_pk, cat in node.items()}
    review, moved = [], 0
    for p in products:
        old = old_category[p.pk]
        target, reason = None, ""
        if old.pk in mapped or old.slug in tree or old.is_archived:
            if p.store_category_id and p.store_category_id in store_node:
                target = store_node[p.store_category_id]
            elif old.pk in mapped:
                options = mapped[old.pk]
                target = options[0]
                if len(options) > 1:
                    reason = f"Escolhida automaticamente entre {', '.join(o.name for o in options)}"
            elif old.slug in tree:
                target = tree[old.slug]
        if target is None:
            continue
        # Box em primeiro lugar: se a subcategoria do menu tiraria o produto de um box em que ele podia entrar,
        # ele fica na categoria equivalente à de box (e vai para a revisão com o menu antigo anotado).
        before = boxes_before[p.pk]
        if not before and old.pk in mapped:  # categoria antiga já arquivada (segunda passada): boxes das equivalentes
            before = set().union(*(_boxes(Category.objects.prefetch_related("box_plans").get(pk=d.pk))
                                   for d in mapped[old.pk]))
            boxes_before[p.pk] = before
        menu_boxes = _boxes(Category.objects.prefetch_related("box_plans", "parent__box_plans")
                            .select_related("parent").get(pk=target.pk))
        if before and not before <= menu_boxes:
            fallback = tree.get(old.slug) or (mapped.get(old.pk) or [None])[0]
            if fallback is not None and fallback.pk != target.pk:
                reason = "; ".join(filter(None, [reason, f"No menu estava em {target.path}, que tiraria do box"]))
                target = fallback
        if target.pk != p.category_id:
            Product.objects.filter(pk=p.pk).update(category=target)
            moved += 1
        target = Category.objects.prefetch_related("box_plans", "parent__box_plans").select_related("parent").get(
            pk=target.pk)
        before, after = boxes_before[p.pk], _boxes(target)
        if before and before != after:
            names = dict(Plan.objects.values_list("pk", "name"))
            reason = "; ".join(filter(None, [reason, "Boxes: antes " + (", ".join(names[i] for i in sorted(before)))
                                             + ", agora " + (", ".join(names[i] for i in sorted(after)) or "nenhum")]))
        if reason:
            review.append({"product_id": p.pk, "product": p.name, "from": old.name,
                           "from_store": str(p.store_category) if p.store_category_id else "",
                           "to": target.path, "reason": reason})

    # Demais categorias fora da árvore: com produto ou ocultas de propósito viram departamento oculto; o resto arquiva.
    in_tree = {c.pk for c in tree.values()}
    for cat in Category.objects.exclude(pk__in=in_tree).exclude(pk__in=mapped):
        if cat.slug in HIDDEN_ROOTS or cat.products.exists():
            changed = []
            if cat.parent_id:
                cat.parent = None
                changed.append("parent")
            if cat.slug in HIDDEN_ROOTS and cat.show_in_store and cat.slug != "originals":
                cat.show_in_store = False
                changed.append("show_in_store")
            if changed:
                cat.save(update_fields=[*changed, "updated_at"])
        elif not cat.is_archived:
            cat.is_archived, cat.show_in_store, cat.is_kit_category = True, False, False
            cat.save(update_fields=["is_archived", "show_in_store", "is_kit_category", "updated_at"])
            for plan in cat.box_plans.all():
                plan.eligible_categories.remove(cat)

    # 4. NF-e em conferência.
    items = 0
    for item in InvoiceItem.objects.filter(category_id__in=list(mapped)).select_related("store_category"):
        dst = store_node.get(item.store_category_id) if item.store_category_id else None
        item.category = dst or mapped[item.category_id][0]
        item.save(update_fields=["category"])
        items += 1

    OperationalSetting.objects.update_or_create(key=DONE_KEY, defaults={
        "value": timezone.now().isoformat(), "description": "Categoria única aplicada (não editar)."})
    if review:
        OperationalSetting.objects.update_or_create(key=REVIEW_KEY, defaults={
            "value": review, "description": "Produtos para revisar depois da categoria única (14/12/2026)."})

    result = {"created": created, "archived": [c.slug for c in Category.objects.filter(pk__in=mapped)],
              "moved_products": moved, "lines_changed": lines_changed, "invoice_items": items, "review": review}
    if dry_run:
        transaction.set_rollback(True)
    return result
