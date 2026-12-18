"""Valor do box na loja e exclusividades de produto (Felipe, 17/12/2026).

- A soma na loja dos produtos de um box tem que ficar acima do preço do box pela meta (padrão 30%).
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


def _cheapest_on_sale(plan):
    return min(r["price_cents"] for r in plan.store_price_table(plan.current_offer()) if r["price_cents"])


def _set_basis(mode):
    from apps.core.models import OperationalSetting

    OperationalSetting.objects.update_or_create(key="box_value_basis", defaults={"value": mode})


def test_box_value_compares_store_sum_with_box_price(seeded):
    care = _care()
    v = box_value.box_value(care)
    # Base padrão (Felipe, 18/12/2026): a modalidade mais barata à venda, não o Mensal.
    assert v["basis_mode"] == "cheapest" and v["enabled"] is True
    assert v["box_price_cents"] == _cheapest_on_sale(care) < care.current_offer().price_for(1)
    assert v["box_price_label"] in ("Trimestral", "Semestral", "Anual")
    assert v["required_cents"] == box_value.round_up_10(v["box_price_cents"] * 1.3)
    assert v["store_total_cents"] == sum(line["store_cents"] or 0 for line in v["lines"])
    # No seed a soma na loja fica abaixo do box: a regra acusa e diz quanto os produtos precisam subir.
    assert v["ok"] is False and v["raise_pct"] > 0
    assert round(v["store_total_cents"] * (1 + v["raise_pct"])) == v["required_cents"]


def test_box_value_uses_price_subscriber_sees_and_ignores_box_only(seeded):
    care = _care()
    stock = box_value.box_value(care)["skus"]
    sku_id = next(iter(stock))
    sku = SKU.objects.get(pk=sku_id)
    # Preço de membro menor que o público: é ele que o assinante vê na loja.
    sku.member_price_cents = sku.price_cents - 500
    sku.save()
    assert box_value.box_value(care)["skus"][sku_id]["store_cents"] == sku.price_cents - 500
    # Exclusivo do box não tem preço na loja: sai da soma.
    sku.purpose = "box"
    sku.save()
    assert sku_id not in box_value.box_value(care)["skus"]


def test_meeting_the_goal_turns_the_rule_ok(seeded, settings):
    care = _care()
    v = box_value.box_value(care)
    factor = 1 + v["raise_pct"] + 0.01
    for sku_id in v["skus"]:
        s = SKU.objects.get(pk=sku_id)
        s.price_cents = round(s.price_cents * factor)
        if s.member_price_cents:
            s.member_price_cents = round(s.member_price_cents * factor)
        s.save()
    after = box_value.box_value(care)
    assert after["ok"] is True and after["raise_pct"] is None and after["value_pct"] >= 0.3


def test_premium_goal_is_editable_and_audited(auth, staff):
    client = auth(staff["financeiro"])
    r = client.post("/api/v1/admin/pricing/plans/", {"box_value_premium_bp": 5000, "reason": "teste"}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["box_value_premium_bp"] == 5000 and box_value.premium_bp() == 5000
    assert "target_margin_bp" in r.json()  # meta de margem segue igual
    assert client.post("/api/v1/admin/pricing/plans/", {"box_value_premium_bp": -1}, format="json").status_code == 400
    assert auth(staff["atendimento"]).post("/api/v1/admin/pricing/plans/", {"box_value_premium_bp": 1},
                                           format="json").status_code == 403


def test_plan_pricing_shows_store_value_and_alerts(auth, staff):
    care = _care()
    client = auth(staff["financeiro"])
    data = client.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {}, format="json").json()
    sv = data["store_value"]
    # A tela simula o Mensal, mas a base do valor na loja é a modalidade mais barata à venda.
    assert data["params"]["commitment_months"] == 1
    assert sv["box_price_cents"] == _cheapest_on_sale(care) < data["params"]["price_cents"] and sv["ok"] is False
    assert any("Valor do box na loja" in a["text"] and sv["box_price_label"] in a["text"] for a in data["alerts"])
    # Simular um preço de box bem menor (no Mensal) faz ele virar o mais barato e o valor na loja passar da meta.
    cheap = data["store_value"]["store_total_cents"] // 2
    sim = client.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {"price_cents": cheap}, format="json").json()
    assert sim["store_value"]["box_price_cents"] == cheap and sim["store_value"]["ok"] is True
    assert sim["store_value"]["box_price_label"] == "Mensal"
    overview = client.get("/api/v1/admin/pricing/plans/").json()
    row = next(p for p in overview["plans"] if p["code"] == "care")
    assert row["store_value_ok"] is False and row["store_total_cents"] == sv["store_total_cents"]


def test_product_pricing_flags_box_products_and_simulates(auth, staff):
    client = auth(staff["financeiro"])
    data = client.get("/api/v1/admin/pricing/products/", {"box": "below"}).json()
    assert data["box_premium_bp"] == 3000 and data["summary"]["box_below"] > 0
    row = data["rows"][0]
    assert row["box"]["ok"] is False and row["box"]["min_store_cents"] > 0
    assert any(a.get("kind") == "box_value" for a in row["alerts"])
    assert row["level"] in ("warn", "danger")
    # Simular o preço mínimo sugerido para o box: a soma sobe e aparece na simulação.
    sku = SKU.objects.get(pk=row["id"])
    sim = client.post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/",
                      {"price_cents": row["box"]["min_store_cents"], "member_price_cents": None}, format="json").json()
    box = sim["boxes"][0]
    assert box["plan"] in row["box"]["plans"]
    assert box["value_pct"] > box["current_value_pct"] and box["min_store_cents"] == row["box"]["min_store_cents"]


def test_cheapest_ignores_modalities_off_the_store(seeded):
    care = _care()
    offer = care.current_offer()
    table = care.store_price_table(offer)
    cheapest = min(table, key=lambda r: r["price_cents"])
    care.hidden_commitments = [cheapest["commitment_months"]]
    care.save()
    v = box_value.box_value(care)
    assert v["box_price_cents"] > cheapest["price_cents"]
    assert v["box_price_cents"] == min(r["price_cents"] for r in care.store_price_table(offer))


def test_basis_can_be_a_fixed_modality_or_off(seeded):
    care = _care()
    _set_basis("1")
    v = box_value.box_value(care)
    assert v["box_price_cents"] == care.current_offer().price_for(1) and v["box_price_label"] == "Mensal"
    _set_basis("off")
    off = box_value.box_value(care)
    # Desligada: a soma segue para consulta, mas nada fica "abaixo da regra" nem pede alta de preço.
    assert off["enabled"] is False and off["ok"] is True and off["raise_pct"] is None and off["required_cents"] is None
    assert off["store_total_cents"] == v["store_total_cents"]
    rules = box_value.sku_box_rules()
    assert rules and all(r["ok"] and not r["raise_pct"] for r in rules.values())


def test_basis_is_editable_and_audited(auth, staff):
    from apps.core.models import AuditLog

    client = auth(staff["financeiro"])
    r = client.post("/api/v1/admin/pricing/plans/", {"box_value_basis": "off", "reason": "vou acompanhar"}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["box_value_basis"] == "off" and box_value.basis_mode() == "off"
    assert AuditLog.objects.filter(action="box_value_basis_changed").exists()
    care = _care()
    data = client.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {}, format="json").json()
    assert not any("Valor do box na loja" in a["text"] for a in data["alerts"])
    products = client.get("/api/v1/admin/pricing/products/").json()
    assert products["box_value_basis"] == "off" and products["summary"]["box_below"] == 0
    assert client.post("/api/v1/admin/pricing/plans/", {"box_value_basis": "2"}, format="json").status_code == 400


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


def test_solo_price_suggestion_reaches_the_goal_and_is_stable(auth, staff):
    """Bug de 18/12/2026: usar a sugestão no preço e o aviso continuar pedindo mais (R$ 42,40 → R$ 49,90)."""
    client = auth(staff["financeiro"])
    row = client.get("/api/v1/admin/pricing/products/", {"box": "below"}).json()["rows"][0]
    sku = SKU.objects.get(pk=row["id"])
    box = client.post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/",
                      {"price_cents": sku.price_cents, "member_price_cents": None}, format="json").json()["boxes"][0]
    assert box["ok"] is False and box["solo_store_cents"] > sku.price_cents
    # Usar o preço sugerido para este produto sozinho: o box chega na meta.
    sim = client.post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/",
                      {"price_cents": box["solo_store_cents"], "member_price_cents": None}, format="json").json()
    after = next(b for b in sim["boxes"] if b["plan"] == box["plan"])
    assert after["ok"] is True and after["solo_store_cents"] is None
    # Salvo o preço, o aviso do produto some (não pede outra alta em cima da anterior).
    sku.price_cents, sku.member_price_cents = box["solo_store_cents"], None
    sku.save()
    rules = box_value.sku_box_rules()
    assert all(p["ok"] for p in rules[sku.pk]["plans"] if p["name"] == box["plan"])
