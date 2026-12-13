"""Ações em lote do /admin (Felipe, 13/12/2026): a tela marca vários itens e chama o mesmo endpoint item a item.

Aqui garantimos que os endpoints aceitam o corpo mínimo que a barra de lote manda (só o campo que muda).
"""

from apps.catalog.models import Product


def test_product_activation_with_only_is_active(seeded, staff, auth):
    client = auth(staff["gestor"])
    products = list(Product.objects.filter(is_active=True)[:2])
    for p in products:
        r = client.patch(f"/api/v1/admin/products/{p.pk}/", {"is_active": False}, format="json")
        assert r.status_code == 200, r.content
    assert Product.objects.filter(pk__in=[p.pk for p in products], is_active=False).count() == 2
    for p in products:
        assert client.patch(f"/api/v1/admin/products/{p.pk}/", {"is_active": True}, format="json").status_code == 200
    assert Product.objects.filter(pk__in=[p.pk for p in products], is_active=True).count() == 2


def test_coupon_activation_with_only_is_active(seeded, staff, auth):
    from apps.backoffice.models import Coupon

    client = auth(staff["gestor"])
    r = client.post("/api/v1/admin/coupons/", {"code": "LOTE10", "kind": "percent", "percent_bp": 1000, "amount_cents": 0,
                                               "min_order_cents": 0, "is_active": True}, format="json")
    assert r.status_code == 201, r.content
    pk = r.json()["id"]
    assert client.patch(f"/api/v1/admin/coupons/{pk}/", {"is_active": False}, format="json").status_code == 200
    assert Coupon.objects.get(pk=pk).is_active is False
