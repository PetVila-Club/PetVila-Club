"""Chave "Aplicar preço de membro" desligada em Configurações (Felipe, 22/12/2026): a loja não anuncia preço de membro."""

import pytest

from apps.catalog.models import SKU

SETTING = "/api/v1/admin/settings/subscriber_price_enabled/"
ADVANTAGE = "/api/v1/club/advantage/"


@pytest.fixture
def sku(seeded):
    sku = (SKU.objects.filter(price_cents__gt=1000, product__is_recurring_food=False, product__is_originals=False)
           .select_related("product").order_by("pk").first())
    SKU.objects.filter(pk=sku.pk).update(member_price_cents=sku.price_cents - 500, member_price_auto=False)
    sku.refresh_from_db()
    return sku


def _switch(auth, staff, value):
    r = auth(staff["gestor"]).patch(SETTING, {"value": value}, format="json")
    assert r.status_code == 200, r.json()


def _detail(api, sku):
    data = api.get(f"/api/v1/catalog/products/{sku.product.slug}/").json()
    return next(s for s in data["skus"] if s["id"] == sku.pk)


def test_product_page_follows_the_switch(api, auth, staff, sku):
    assert _detail(api, sku)["member_price_cents"] == sku.price_cents - 500
    _switch(auth, staff, False)
    off = _detail(api, sku)
    assert off["member_price_cents"] is None and off["price_cents"] == sku.price_cents
    _switch(auth, staff, True)  # os preços continuam cadastrados: ligar de novo traz tudo de volta
    assert _detail(api, sku)["member_price_cents"] == sku.price_cents - 500


def test_members_only_product_shows_store_price(api, auth, staff, sku):
    SKU.objects.filter(pk=sku.pk).update(purpose="members")
    _switch(auth, staff, False)
    off = _detail(api, sku)
    assert off["exclusive"] == "members" and off["locked"]
    assert off["member_price_cents"] is None and off["list_price_cents"] == sku.price_cents


@pytest.mark.parametrize("calculator", [True, False])
def test_store_knows_right_away(api, auth, staff, sku, calculator):
    auth(staff["gestor"]).patch("/api/v1/admin/club-advantage/", {"enabled": calculator}, format="json")
    assert api.get(ADVANTAGE).json()["member_price_enabled"] is True  # deixa a resposta em cache
    _switch(auth, staff, False)
    data = api.get(ADVANTAGE).json()
    assert data["enabled"] is calculator and data["member_price_enabled"] is False
    assert not data.get("highlights")


def test_switch_during_calculation_is_not_cached_in_the_wrong_state(seeded, monkeypatch):
    from apps.backoffice import club_advantage
    from apps.core.models import OperationalSetting

    def switch(value):
        OperationalSetting.objects.update_or_create(key="subscriber_price_enabled", defaults={"value": value})

    real = club_advantage.department_discounts

    def slow():
        switch(True)  # alguém liga a chave enquanto a resposta "desligada" está sendo montada
        return real()

    switch(False)
    monkeypatch.setattr(club_advantage, "department_discounts", slow)
    club_advantage.cached_public_payload()
    monkeypatch.setattr(club_advantage, "department_discounts", real)
    switch(False)
    assert club_advantage.cached_public_payload()["member_price_enabled"] is False
