"""Valor do box na loja e exclusividades de produto (Felipe, 17/12/2026).

- Valor do box na loja: só informação desde 21/12/2026 (avulso = preço público + frete; membro = preço de membro),
  comparado ao box Mensal. Não há meta nem alerta nos produtos.
- Produto pode ser exclusivo do box (aparece no catálogo, não vende) ou exclusivo para membros (só membro compra).
"""

from apps.backoffice import box_value
from apps.catalog.models import SKU
from apps.plans.models import Plan
from apps.subscriptions.models import Subscription


def _care():
    return Plan.objects.get(code="care")


def _sku(slug):
    return SKU.objects.select_related("product").get(product__slug=slug)


def _items(data):
    return data["results"] if isinstance(data, dict) else data


def _make_member(user):
    Subscription.objects.create(user=user, kind="kit", status="active", price_cents=20990, billing_type="PIX",
                                shipping_address={}, dog=user.dogs.first())


# ---------------------------------------------------------------- valor do box na loja


def test_box_value_compares_avulso_and_member_with_monthly_box(seeded):
    from apps.core.models import OperationalSetting

    OperationalSetting.objects.update_or_create(key="shipping_reserve_price_cents", defaults={"value": 1890})
    care = _care()
    v = box_value.box_value(care)
    # Comparação justa (Felipe, 21/12/2026): o box Mensal, não a modalidade mais barata.
    assert v["box_price_cents"] == care.current_offer().price_for(1) and v["box_price_label"] == "Mensal"
    assert v["store_total_cents"] == sum(line["store_cents"] or 0 for line in v["lines"])
    assert v["public_total_cents"] == sum(line["public_cents"] or 0 for line in v["lines"])
    assert v["public_total_cents"] >= v["store_total_cents"]
    # Avulso paga frete: poucos pedidos no seed, então vale o frete de reserva.
    assert v["shipping_source"] == "reserve" and v["shipping_cents"] == 1890
    assert v["avulso_total_cents"] == v["public_total_cents"] + 1890
    assert v["value_pct"] == (v["avulso_total_cents"] - v["box_price_cents"]) / v["box_price_cents"]
    # Nada de meta, alta sugerida ou "ok".
    assert not {"ok", "required_cents", "raise_pct", "premium_bp", "enabled"} & set(v)


def test_box_value_uses_price_subscriber_sees_and_ignores_box_only(seeded):
    care = _care()
    stock = box_value.box_value(care)["skus"]
    sku_id = next(iter(stock))
    sku = SKU.objects.get(pk=sku_id)
    # Preço de membro menor que o público: é ele que o assinante vê na loja; o avulso segue no público.
    sku.member_price_cents = sku.price_cents - 500
    sku.save()
    info = box_value.box_value(care)["skus"][sku_id]
    assert info["store_cents"] == sku.price_cents - 500 and info["public_cents"] == sku.price_cents
    # Exclusivo do box não tem preço na loja: sai da soma.
    sku.purpose = "box"
    sku.save()
    assert sku_id not in box_value.box_value(care)["skus"]


def test_old_rule_settings_are_gone(auth, staff):
    client = auth(staff["financeiro"])
    r = client.get("/api/v1/admin/pricing/plans/")
    assert r.status_code == 200 and "box_value_premium_bp" not in r.json() and "box_value_basis" not in r.json()
    # Os campos antigos são ignorados (a meta de margem segue igual).
    r = client.post("/api/v1/admin/pricing/plans/", {"box_value_premium_bp": 5000, "box_value_basis": "off"}, format="json")
    assert r.status_code == 200 and "target_margin_bp" in r.json()


def test_plan_pricing_shows_store_value_without_alert(auth, staff):
    care = _care()
    client = auth(staff["financeiro"])
    data = client.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {}, format="json").json()
    sv = data["store_value"]
    assert sv["box_price_cents"] == data["params"]["price_cents"] and sv["avulso_total_cents"]
    assert not any("Valor do box na loja" in a["text"] for a in data["alerts"])
    # Simular o preço do Mensal muda a comparação.
    sim = client.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {"price_cents": 1000}, format="json").json()
    assert sim["store_value"]["box_price_cents"] == 1000
    overview = client.get("/api/v1/admin/pricing/plans/").json()
    row = next(p for p in overview["plans"] if p["code"] == "care")
    assert row["avulso_total_cents"] == sv["avulso_total_cents"] and row["store_total_cents"] == sv["store_total_cents"]


def test_product_pricing_has_no_box_alert(auth, staff):
    client = auth(staff["financeiro"])
    data = client.get("/api/v1/admin/pricing/products/", {"box": "1"}).json()
    assert data["rows"] and "box_below" not in data["summary"] and data["summary"]["in_boxes"] == len(data["rows"])
    for row in data["rows"]:
        assert row["box"]["plans"] and set(row["box"]) == {"plans"}
        assert not any(a.get("kind") == "box_value" or "box" in a["text"] for a in row["alerts"])
    # Simulação: mostra os valores do box com o preço novo, sem meta.
    row = data["rows"][0]
    sku = SKU.objects.get(pk=row["id"])
    sim = client.post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/",
                      {"price_cents": sku.price_cents + 1000, "member_price_cents": None}, format="json").json()
    box = sim["boxes"][0]
    assert box["plan"] in row["box"]["plans"] and box["avulso_total_cents"] == box["public_total_cents"] + box["shipping_cents"]
    now = client.post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/",
                      {"price_cents": sku.price_cents, "member_price_cents": None}, format="json").json()["boxes"][0]
    assert box["public_total_cents"] > now["public_total_cents"]
    assert not {"ok", "solo_store_cents", "raise_pct"} & set(box)


# ---------------------------------------------------------------- exclusividades


def test_box_only_product_shows_in_catalog_without_price(seeded, api):
    s = _sku("escova-pelos")
    s.purpose = "box"
    s.save()
    data = api.get(f"/api/v1/catalog/products/{s.product.slug}/").json()
    assert data["exclusive"] == "box" and data["locked"] is True and data["sellable"] is False
    assert data["from_price_cents"] is None and data["from_member_price_cents"] is None
    assert any(b["code"] == "care" for b in data["boxes"])
    sku = data["skus"][0]
    assert sku["price_cents"] is None and sku["list_price_cents"] is None and sku["exclusive"] == "box"
    listing = _items(api.get("/api/v1/catalog/products/", {"q": s.product.name}).json())
    assert any(p["slug"] == s.product.slug and p["exclusive"] == "box" for p in listing)
    q = api.post("/api/v1/checkout/quote/", {"items": [{"sku_id": s.pk, "quantity": 1}], "cep": "01310100"}, format="json")
    assert q.json()["can_checkout"] is False


def test_members_only_product_visible_to_all_but_only_members_buy(seeded, api, auth, tutor):
    s = _sku("bolinha-vila")
    s.purpose = "members"
    s.save()
    data = api.get(f"/api/v1/catalog/products/{s.product.slug}/").json()
    assert data["exclusive"] == "members" and data["locked"] is True and data["sellable"] is True
    assert data["from_price_cents"] == s.price_cents  # o visitante vê o produto e o preço
    item = {"items": [{"sku_id": s.pk, "quantity": 1}], "cep": "01310100"}
    q = api.post("/api/v1/checkout/quote/", item, format="json").json()
    assert q["can_checkout"] is False and any("exclusivo para membros" in p for p in q["problems"])

    client = auth(tutor)
    assert client.post("/api/v1/checkout/quote/", item, format="json").json()["can_checkout"] is False
    _make_member(tutor)
    assert client.get(f"/api/v1/catalog/products/{s.product.slug}/").json()["locked"] is False
    q = client.post("/api/v1/checkout/quote/", item, format="json").json()
    assert not any("exclusivo" in p for p in q["problems"]) and q["lines"][0]["sku_id"] == s.pk


def test_members_only_product_still_goes_into_boxes(seeded):
    s = _sku("escova-pelos")
    s.purpose = "members"
    s.save()
    from apps.plans.box_stock import composition_stock

    comp = _care().current_composition()
    names = {p["name"] for line in composition_stock(comp)["lines"] for p in line["products"]}
    assert s.display_name in names


def test_admin_saves_exclusivity_on_sku(auth, staff):
    s = _sku("bolinha-vila")
    r = auth(staff["gestor"]).patch(f"/api/v1/admin/skus/{s.pk}/", {"purpose": "members"}, format="json")
    assert r.status_code == 200, r.content
    s.refresh_from_db()
    assert s.purpose == "members" and s.exclusive == "members"
