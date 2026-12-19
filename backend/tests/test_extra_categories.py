"""Mais de uma categoria por produto (Felipe, 19/12/2026): o mordedor bolinha porta-petisco é mordedor e brinquedo.

A categoria principal segue mandando em boxes, margem, prefixo do SKU, NF-e e financeiro; as extras só fazem o
produto aparecer também nessas categorias da loja (menu, vitrine da categoria/departamento e busca).
"""

from apps.catalog.models import Category, Product


def _store(api, **params):
    res = api.get("/api/v1/catalog/products/", params)
    assert res.status_code == 200, res.content
    return {p["slug"]: p for p in res.json()}


def _pick(visible):
    """Um produto visível na loja e uma subcategoria de outro departamento."""
    product = Product.objects.select_related("category__parent").filter(slug__in=visible).first()
    other = next(c for c in Category.objects.filter(parent__isnull=False, is_archived=False, show_in_store=True,
                                                     parent__show_in_store=True)
                 if c.parent_id != product.category.department.pk)
    return product, other


def test_extra_category_shows_product_in_both_sections(seeded, staff, auth, api):
    product, other = _pick(set(_store(api)))
    assert product.slug not in _store(api, section=other.slug)

    client = auth(staff["gestor"])
    r = client.patch(f"/api/v1/admin/products/{product.pk}/", {"extra_categories": [other.pk]}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["extra_categories"] == [other.pk]
    assert r.json()["category"] == product.category_id  # a principal não muda

    # Aparece na subcategoria extra, no departamento dela e continua na própria.
    assert product.slug in _store(api, section=other.slug)
    assert product.slug in _store(api, section=other.parent.slug)
    assert product.slug in _store(api, section=product.category.slug)
    item = _store(api, section=other.slug)[product.slug]
    assert item["store_category"]["slug"] == product.category.slug
    assert item["also_in"] == [{"slug": other.slug, "name": other.name,
                                "parent": {"slug": other.parent.slug, "name": other.parent.name}}]
    # Sem duplicar na lista geral.
    res = api.get("/api/v1/catalog/products/")
    assert [p["slug"] for p in res.json()].count(product.slug) == 1

    # Busca pelo nome da categoria extra também acha.
    res = api.get("/api/v1/catalog/products/", {"q": other.name})
    assert product.slug in [p["slug"] for p in res.json()]

    # Tirar a extra: some de lá.
    assert client.patch(f"/api/v1/admin/products/{product.pk}/", {"extra_categories": []}, format="json").status_code == 200
    assert product.slug not in _store(api, section=other.slug)


def test_main_category_is_not_repeated_in_extras(seeded, staff, auth):
    client = auth(staff["gestor"])
    product = Product.objects.filter(is_active=True).first()
    other = Category.objects.filter(parent__isnull=False, is_archived=False).exclude(pk=product.category_id).first()
    r = client.patch(f"/api/v1/admin/products/{product.pk}/",
                     {"extra_categories": [product.category_id, other.pk]}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["extra_categories"] == [other.pk]
    # Trocar a principal para a que estava nas extras: ela sai das extras.
    r = client.patch(f"/api/v1/admin/products/{product.pk}/", {"category": other.pk}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["extra_categories"] == []


def test_archived_category_is_refused(seeded, staff, auth):
    client = auth(staff["gestor"])
    product = Product.objects.filter(is_active=True).first()
    archived = Category.objects.create(slug="velha-teste", name="Velha", is_archived=True)
    r = client.patch(f"/api/v1/admin/products/{product.pk}/", {"extra_categories": [archived.pk]}, format="json")
    assert r.status_code == 400
