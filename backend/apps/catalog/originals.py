"""PetVila Originals: linha de produtos próprios, suspensa no lançamento (01/12/2026).

O cadastro (Product.is_originals, a categoria de kit `originals`) fica preservado para reativação futura.
Enquanto a chave `originals_enabled` estiver desligada (padrão), nenhum Original aparece, é vendido,
entra em composição de box ou é escolhido pela curadoria. Não há funcionalidade nova aqui: só a trava.
"""

from __future__ import annotations

ORIGINALS_CATEGORY_SLUG = "originals"


def originals_enabled() -> bool:
    from apps.core.services import get_setting

    return bool(get_setting("originals_enabled"))


def is_originals_category(category) -> bool:
    return category is not None and (
        category.slug == ORIGINALS_CATEGORY_SLUG or category.products.filter(is_originals=True).exists()
        and not category.products.filter(is_originals=False).exists()
    )


def sku_blocked(sku) -> bool:
    """SKU de um Original enquanto a linha está suspensa."""
    return bool(sku.product.is_originals) and not originals_enabled()


def hide_products(qs, prefix: str = ""):
    """Remove Originals de um queryset (de Product, ou de outro modelo com `prefix` até o produto)."""
    if originals_enabled():
        return qs
    return qs.exclude(**{f"{prefix}is_originals": True})


def hide_categories(qs):
    if originals_enabled():
        return qs
    return qs.exclude(slug=ORIGINALS_CATEGORY_SLUG)


def is_originals_extra(extra) -> bool:
    text = " ".join(str(v) for v in (extra.values() if isinstance(extra, dict) else [extra]))
    return "original" in text.lower()


def public_extras(extras: list) -> list:
    if originals_enabled():
        return list(extras or [])
    return [e for e in (extras or []) if not is_originals_extra(e)]
