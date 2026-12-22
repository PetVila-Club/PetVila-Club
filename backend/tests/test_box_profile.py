"""Indicação para o box no /admin (porte, conferência, restrições) e o aviso da curadoria com o nome dos produtos."""

from apps.catalog.models import SKU
from apps.core.models import AuditLog
from apps.curation.models import CycleKit
from apps.plans.models import Plan

from .test_three_boxes_curation import _paid_cycle

A = "/api/v1/admin"


def _care_skus():
    ids = {c for line in Plan.objects.get(code="care").current_composition().ordered_lines() for c in line.matching_category_ids()}
    return SKU.objects.filter(product__category__in=ids)


def test_incomplete_products_are_named_and_admin_can_fix_and_regenerate(auth, api, tutor, staff):
    _care_skus().update(attributes_complete=False, suitable_sizes=[])  # como nasce todo produto criado no /admin
    kit = CycleKit.objects.get(cycle=_paid_cycle(auth, api, tutor))
    assert kit.status == "needs_review" and not kit.active_lines.exists()
    text = " ".join(kit.review_reasons)
    assert "Indicação para o box" in text and "falta porte e conferência" in text
    assert any(s.display_name in text for s in _care_skus())

    gestor = auth(staff["gestor"])
    for sku in _care_skus():
        r = gestor.patch(f"{A}/skus/{sku.pk}/", {"suitable_sizes": ["pequeno", "medio", "grande"], "attributes_complete": True},
                         format="json")
        assert r.status_code == 200, r.json()
        assert r.json()["missing_box_data"] == []
    # O kit em revisão gera outra sugestão direto, sem precisar rejeitar antes.
    assert gestor.post(f"{A}/kits/{kit.pk}/regenerate/", {}, format="json").status_code == 200
    kit.refresh_from_db()
    assert kit.active_lines.exists() and "Indicação para o box" not in " ".join(kit.review_reasons)


def test_box_profile_validation_restriction_and_audit(auth, staff):
    gestor = auth(staff["gestor"])
    sku = _care_skus().first()
    sku.suitable_sizes, sku.attributes_complete = [], False
    sku.save()
    url = f"{A}/skus/{sku.pk}/"
    assert gestor.patch(url, {"attributes_complete": True}, format="json").status_code == 400
    assert gestor.patch(url, {"suitable_sizes": ["gigante"]}, format="json").status_code == 400
    body = {"suitable_sizes": ["grande"], "contains": ["frango"], "attributes_complete": True}
    assert gestor.patch(url, body, format="json").json()["contains"] == ["frango"]
    assert AuditLog.objects.filter(action="sku_box_profile_changed", object_id=str(sku.pk)).count() == 1

    from apps.curation.engine import check_compatibility

    sku.refresh_from_db()
    assert check_compatibility(sku, {"size": "grande", "restrictions": ["frango"]}).status == "blocked"
    assert check_compatibility(sku, {"size": "grande", "restrictions": []}).status == "ok"


def test_out_of_stock_products_are_named(auth, api, tutor):
    from apps.inventory.models import StockLevel

    StockLevel.objects.filter(sku__in=_care_skus()).update(physical=0, reserved=0)
    kit = CycleKit.objects.get(cycle=_paid_cycle(auth, api, tutor))
    assert "sem estoque: " in " ".join(kit.review_reasons)
