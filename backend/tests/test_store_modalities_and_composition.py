"""Modalidades ligadas/desligadas por box no /admin e composição (vagas e quantidades) exposta na loja."""

from apps.plans.models import Plan
from apps.subscriptions.models import Subscription

from .test_subscription_flow import contract


def _public(api, code):
    return next(p for p in api.get("/api/v1/plans/").json() if p["code"] == code)


def test_store_shows_composition_quantities_without_products(api, seeded):
    happy = _public(api, "happy")
    items = happy["composition"]["items"]
    assert {"name": "Brinquedos", "quantity": 2} in items
    assert {"name": "Mordedor resistente", "quantity": 1} in items
    assert happy["composition"]["total_items"] == 3
    assert happy["composition"]["categories"] == [i["name"] for i in items]
    text = str(happy)
    assert "skus" not in text and "sku" not in text  # a surpresa é o item: nenhum produto escolhido sai na API


def test_gestor_hides_modalities_and_store_and_checkout_follow(auth, api, staff, tutor):
    gestor = auth(staff["gestor"])
    care = Plan.objects.get(code="care")
    response = gestor.patch(f"/api/v1/admin/plans/{care.pk}/", {"hidden_commitments": [1, 6]}, format="json")
    assert response.status_code == 200, response.json()
    assert response.json()["hidden_commitments"] == [1, 6]

    offer = _public(api, "care")["offer"]
    assert [row["commitment_months"] for row in offer["prices"]] == [3, 12]
    assert offer["commitment_options"] == [3, 12]
    assert offer["from_price_cents"] == 19990
    assert offer["price_cents"] == 21990  # Mensal fora: o preço de referência vira o da primeira modalidade à venda
    assert _public(api, "care")["available"] is True

    blocked = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")], plan="care", commitment=6)
    assert blocked.status_code == 400
    assert "modalidade não está disponível" in blocked.json()["detail"]
    ok = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")], plan="care", commitment=3)
    assert ok.status_code == 201, ok.json()

    # Os outros boxes não mudam.
    assert [r["commitment_months"] for r in _public(api, "happy")["offer"]["prices"]] == [1, 3, 6, 12]


def test_existing_subscription_keeps_hidden_modality(auth, api, staff, tutor):
    response = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")], plan="care", commitment=12)
    sub = Subscription.objects.get(pk=response.json()["subscriptions"][0]["id"])
    care = Plan.objects.get(code="care")
    auth(staff["gestor"]).patch(f"/api/v1/admin/plans/{care.pk}/", {"hidden_commitments": [12]}, format="json")
    sub.refresh_from_db()
    assert sub.commitment_months == 12 and sub.price_cents == 19990


def test_cannot_hide_every_modality_or_unknown_one(auth, staff):
    gestor = auth(staff["gestor"])
    care = Plan.objects.get(code="care")
    assert gestor.patch(f"/api/v1/admin/plans/{care.pk}/", {"hidden_commitments": [1, 3, 6, 12]}, format="json").status_code == 400
    assert gestor.patch(f"/api/v1/admin/plans/{care.pk}/", {"hidden_commitments": [2]}, format="json").status_code == 400
    care.refresh_from_db()
    assert care.hidden_commitments == []


def test_only_gestor_changes_modalities(auth, staff):
    care = Plan.objects.get(code="care")
    response = auth(staff["curador"]).patch(f"/api/v1/admin/plans/{care.pk}/", {"hidden_commitments": [1]}, format="json")
    assert response.status_code == 403
