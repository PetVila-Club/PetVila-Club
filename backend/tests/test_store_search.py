"""Busca do cabeçalho da loja (18/12/2026): categoria, acento, plural, sinônimo, sugestões enquanto digita."""

import pytest

from apps.catalog.models import Category, Product
from apps.catalog.search import stem, tokens


def test_tokens_ignore_accent_plural_and_stopwords():
    assert tokens("Rações para cães") == ["racao"]
    assert tokens("Brinquedos de corda") == ["brinquedo", "corda"]
    assert tokens("Mordedores recheáveis") == ["mordedor", "recheavel"]
    assert stem("acessorios") == "acessorio"


def _search(api, q):
    res = api.get("/api/v1/catalog/search/", {"q": q})
    assert res.status_code == 200, res.content
    return res.json()


def _list(api, q):
    res = api.get("/api/v1/catalog/products/", {"q": q})
    assert res.status_code == 200
    return [p["slug"] for p in res.json()]


@pytest.mark.django_db
def test_department_name_opens_department(seeded, api):
    dept = Category.objects.get(slug="alimentos")
    dept.name = "Alimentação"
    dept.save()
    data = _search(api, "alimentação")
    assert data["section"]["slug"] == "alimentos"
    # Sem acento e no plural também.
    assert _search(api, "alimentacao")["section"]["slug"] == "alimentos"
    # A lista de produtos também acha pelo departamento (antes vinha vazia).
    found = _list(api, "alimentação")
    assert found and all(Product.objects.get(slug=s).category.department == dept for s in found)


@pytest.mark.django_db
def test_racao_finds_food_and_suggests_categories(seeded, api):
    data = _search(api, "ração")
    slugs = {c["slug"] for c in data["categories"]}
    assert {"racao-seca", "racao-umida"} <= slugs
    found = _list(api, "racao")
    assert found, "ração precisa achar produtos"
    assert all(Product.objects.get(slug=s).category.department.slug == "alimentos" for s in found)


@pytest.mark.django_db
def test_brinquedo_de_corda(seeded, api):
    data = _search(api, "brinquedo de corda")
    assert data["section"]["slug"] == "mordedor-corda"
    assert "corda-algodao" in _list(api, "brinquedos de corda")[:3]


@pytest.mark.django_db
def test_typing_prefix_and_typo(seeded, api):
    assert "corda-algodao" in [p["slug"] for p in _search(api, "cord")["products"]]
    assert "corda-algodao" in _list(api, "corda algodao")
    assert "corda-algodao" in _list(api, "cordaa")


@pytest.mark.django_db
def test_hidden_category_is_not_suggested(seeded, api):
    Category.objects.filter(slug="mordedor-corda").update(show_in_store=False)
    data = _search(api, "brinquedo de corda")
    assert data["section"] is None or data["section"]["slug"] != "mordedor-corda"
    assert all(c["slug"] != "mordedor-corda" for c in data["categories"])


@pytest.mark.django_db
def test_empty_query(seeded, api):
    assert _search(api, "  ")["products"] == []
    assert len(_list(api, "")) > 0
