"""Painel de gestão: parâmetros, alertas, auditoria, integrações, categorias, frete e vagas do box."""

from apps.catalog.models import Category
from apps.core.models import OperationalAlert
from apps.core.services import get_setting
from apps.plans.models import Plan
from apps.plans.services import clone_composition


def test_settings_typed_and_gestor_only(auth, staff):
    rows = auth(staff["operacao"]).get("/api/v1/admin/settings/").json()
    assert any(r["key"] == "support_sla_hours" for r in rows["settings"]) and rows["can_edit"] is False
    assert auth(staff["operacao"]).patch("/api/v1/admin/settings/support_sla_hours/", {"value": 24}, format="json").status_code == 403
    g = auth(staff["gestor"])
    assert g.patch("/api/v1/admin/settings/support_sla_hours/", {"value": "24"}, format="json").status_code == 400
    assert g.patch("/api/v1/admin/settings/fiscal_required_for_shipping/", {"value": 1}, format="json").status_code == 400
    assert g.patch("/api/v1/admin/settings/support_sla_hours/", {"value": 24}, format="json").status_code == 200
    assert get_setting("support_sla_hours") == 24
    assert g.patch("/api/v1/admin/settings/nao_existe/", {"value": 1}, format="json").status_code == 400


def test_alerts_resolve_needs_resolution_and_audit(auth, staff):
    a = OperationalAlert.objects.create(kind="stockout", title="Ruptura de teste")
    op = auth(staff["operacao"])
    data = op.get("/api/v1/admin/alerts/manage/").json()
    assert data["alerts"][0]["id"] == a.pk
    assert op.patch(f"/api/v1/admin/alerts/{a.pk}/", {"status": "resolved"}, format="json").status_code == 400
    resp = op.patch(f"/api/v1/admin/alerts/{a.pk}/", {"status": "resolved", "resolution": "Reposto"}, format="json")
    assert resp.status_code == 200 and resp.json()["status"] == "resolved"
    assert auth(staff["operacao"]).get("/api/v1/admin/audit/").status_code == 403
    log = auth(staff["gestor"]).get("/api/v1/admin/audit/?q=alert_updated").json()
    assert log["entries"][0]["action"] == "alert_updated"
    integ = auth(staff["financeiro"]).get("/api/v1/admin/integrations/").json()
    assert integ["asaas"]["mode"] == "fake" and "provider" in integ["email"]


def test_taxonomy(auth, staff):
    """Categoria única (14/12/2026): departamento › subcategoria num cadastro só."""
    op = auth(staff["operacao"])
    dept = Category.objects.get(slug="acessorios")
    data = op.post("/api/v1/admin/taxonomy/category/", {"name": "Camas", "parent": dept.pk}, format="json").json()
    new = next(c for c in data["categories"] if c["name"] == "Camas")
    assert new["parent"] == dept.pk and new["slug"] == "camas" and new["path"] == "Acessórios › Camas"
    child = Category.objects.get(slug="passeio")
    assert op.patch(f"/api/v1/admin/taxonomy/category/{dept.pk}/", {"parent": child.pk}, format="json").status_code == 400
    op.patch(f"/api/v1/admin/taxonomy/category/{new['id']}/", {"show_in_store": False}, format="json")
    assert Category.objects.get(pk=new["id"]).show_in_store is False
    assert "store_categories" not in data and "kit_categories" not in data
    assert op.post("/api/v1/admin/taxonomy/tag/", {"name": "Sem glúten", "kind": "feature"}, format="json").status_code == 200
    assert auth(staff["atendimento"]).post("/api/v1/admin/taxonomy/tag/", {"name": "x", "kind": "feature"}, format="json").status_code == 403
    assert op.get("/api/v1/admin/shipping-zones/").status_code == 404  # tabela de regiões saiu (11/12/2026)


def test_subcategory_inherits_department_rules_and_boxes(auth, staff):
    from apps.catalog.models import Product

    gestor = auth(staff["gestor"])
    happy = Plan.objects.get(code="happy")
    brinquedos, pelucia = Category.objects.get(slug="brinquedos"), Category.objects.get(slug="pelucia")
    r = gestor.patch(f"/api/v1/admin/taxonomy/category/{brinquedos.pk}/",
                     {"margin_target_bp": 4500, "member_discount_bp": 1000}, format="json")
    assert r.status_code == 200, r.json()
    row = next(c for c in r.json()["categories"] if c["id"] == pelucia.pk)
    assert row["boxes"] == [happy.name] and row["boxes_inherited"] and row["box_ids"] == []
    assert row["inherited"]["margin_target_bp"] == 4500 and row["margin_target_bp"] is None
    pelucia.refresh_from_db()
    assert pelucia.effective("member_discount_bp") == 1000
    # produto da subcategoria aparece na loja pelo departamento e pela subcategoria
    p = Product.objects.filter(category=pelucia, is_active=True).first()
    if p:
        api = auth(staff["gestor"])
        body = api.get("/api/v1/catalog/products/?section=brinquedos").json()
        slugs = {x["slug"] for x in (body["results"] if isinstance(body, dict) else body)}
        assert p.slug in slugs


def test_composition_slots_only_in_draft(auth, staff):
    plan = Plan.objects.get(code="care")
    current = plan.current_composition()
    g = auth(staff["gestor"])
    assert g.put(f"/api/v1/admin/composition-slots/{current.pk}/", {"lines": []}, format="json").status_code == 400
    draft = clone_composition(current, staff["gestor"])
    data = g.get(f"/api/v1/admin/composition-slots/{draft.pk}/").json()
    assert data["editable"] and data["lines"]
    cats = [c["id"] for c in data["kit_categories"]][:2]
    lines = [{"label": "Vaga dupla", "quantity": 2, "categories": cats}] + [
        {"label": l["label"], "quantity": l["quantity"], "categories": l["categories"]} for l in data["lines"][1:]]
    resp = g.put(f"/api/v1/admin/composition-slots/{draft.pk}/", {"lines": lines}, format="json")
    assert resp.status_code == 200, resp.json()
    first = resp.json()["lines"][0]
    assert first["label"] == "Vaga dupla" and sorted(first["categories"]) == sorted(cats)
    assert auth(staff["operacao"]).get(f"/api/v1/admin/composition-slots/{draft.pk}/").status_code == 403
    assert Category.objects.filter(pk__in=cats).count() == 2


def test_delete_kit_category_only_when_unused(auth, staff):
    from apps.catalog.models import Category, Product

    op = auth(staff["operacao"])
    legacy = Category.objects.create(slug="biobone-teste", name="BioBone mordedor natural", is_kit_category=False)
    p = Product.objects.create(name="Osso X", slug="osso-x", category=legacy)
    r = op.delete(f"/api/v1/admin/taxonomy/category/{legacy.pk}/")
    assert r.status_code in (400, 409) and "Osso X" in r.json()["detail"]
    p.category = Category.objects.get(slug="mordedor-natural")
    p.save()
    assert op.delete(f"/api/v1/admin/taxonomy/kit-category/{legacy.pk}/").status_code == 200  # nome antigo ainda vale
    assert not Category.objects.filter(pk=legacy.pk).exists()
    # departamento com subcategorias não sai
    r = op.delete(f"/api/v1/admin/taxonomy/category/{Category.objects.get(slug='brinquedos').pk}/")
    assert r.status_code in (400, 409) and "subcategorias" in r.json()["detail"].lower()
    # categoria das vagas dos boxes não sai
    boxed = Category.objects.get(slug="snacks-naturais")
    Product.objects.filter(category=boxed).update(category=Category.objects.get(slug="snacks"))
    r = op.delete(f"/api/v1/admin/taxonomy/category/{boxed.pk}/")
    assert r.status_code in (400, 409) and "box" in r.json()["detail"].lower()


def test_kit_category_is_editable_with_its_boxes(auth, staff):
    from apps.catalog.models import Category
    from apps.plans.models import Plan

    gestor = auth(staff["gestor"])
    cat = Category.objects.get(slug="escovacao")
    happy, care = Plan.objects.get(code="happy"), Plan.objects.get(code="care")
    r = gestor.patch(f"/api/v1/admin/taxonomy/category/{cat.pk}/",
                     {"name": "Escovação e pelos", "box_ids": [care.pk, happy.pk]}, format="json")
    assert r.status_code == 200, r.json()
    row = next(c for c in r.json()["categories"] if c["id"] == cat.pk)
    assert row["name"] == "Escovação e pelos" and sorted(row["box_ids"]) == sorted([care.pk, happy.pk])
    cat.refresh_from_db()
    assert cat.shared_between_boxes and cat.is_kit_category  # dois boxes: vira compartilhada
    r = gestor.patch(f"/api/v1/admin/taxonomy/category/{cat.pk}/", {"box_ids": [care.pk]}, format="json")
    assert not happy.eligible_categories.filter(pk=cat.pk).exists()
    assert care.eligible_categories.filter(pk=cat.pk).exists()
