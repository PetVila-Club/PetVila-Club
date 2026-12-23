"""Modelos de box: salvar uma composição validada e reusar em outros kits (pedido do Felipe, 23/12/2026)."""

import pytest

from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.models import AuditLog
from apps.curation import box_templates, engine
from apps.curation import services as curation
from apps.curation.models import BoxTemplate, KitLine
from apps.inventory import services as stock
from apps.plans.models import Plan

from .test_box_value_fill import _kit, value_on  # noqa: F401

URL = "/api/v1/admin/box-templates/"


def _ids(kit):
    return set(kit.active_lines.values_list("sku_id", flat=True))


def _alternative(kit):
    """Outra composição que serve para o cão do kit: em cada vaga, um produto que não está nele (se houver)."""
    now, picked = _ids(kit), []
    for line in kit.composition.ordered_lines():
        ok = [s for s in SKU.objects.filter(product__category__in=line.matching_category_ids(), is_active=True)
              .select_related("product").order_by("pk")
              if engine.check_compatibility(s, kit.profile_version.data).status == "ok" and s.stock.available > 0
              and s.pk not in picked]
        picked.append(next((s.pk for s in ok if s.pk not in now), ok[0].pk))
    assert set(picked) != now
    return picked


def _plan_row(client, plan):
    data = client.get(URL).json()
    return next(p for p in data["plans"] if p["id"] == plan.pk)


def test_product_that_fits_two_slots_covers_the_empty_one():
    class S:
        def __init__(self, pk, cat):
            self.pk, self.product = pk, type("P", (), {"category_id": cat})()

    slots = [(1, "Brinquedos", {10, 11}), (2, "Mordedores", {11})]
    taken, empty = box_templates.assign_slots([S(1, 11), S(2, 10), S(3, 10)], slots)
    assert taken == {1: 2, 2: 1, 3: 1} and empty == []
    taken, empty = box_templates.assign_slots([S(2, 10), S(9, 99)], slots)
    assert taken == {2: 1} and empty == ["Mordedores"]


def test_save_a_kit_as_template_and_see_todays_numbers(auth, api, tutor, staff, value_on):  # noqa: F811
    care, kit = _kit(auth, api, tutor)
    client = auth(staff["curador"])
    assert client.get(f"/api/v1/admin/kits/{kit.pk}/").json()["can_save_template"] is True
    res = client.post(URL, {"kit_id": kit.pk, "name": "  Care   clássico ", "notes": "Deu certo"}, format="json")
    assert res.status_code == 201, res.content
    template = BoxTemplate.objects.get()
    assert (template.name, template.plan_id, template.created_by) == ("Care clássico", care.pk, staff["curador"])
    assert set(template.skus.values_list("pk", flat=True)) == _ids(kit)
    row = _plan_row(client, care)["templates"][0]
    assert row["problems"] == [] and row["within_budget"] and row["reaches_value"]
    assert row["cost_cents"] == curation.kit_cost_cents(kit) and row["value_cents"] == curation.kit_value(kit)["value_cents"]
    assert row["boxes_possible"] == min(s.stock.available for s in template.skus.all()) > 0
    assert AuditLog.objects.filter(action="box_template_created").exists()

    # Os números seguem o cadastro e o estoque de hoje.
    sku = template.skus.select_related("stock").first()
    SKU.objects.filter(pk=sku.pk).update(cost_cents=9_000_000)
    stock.adjust(sku, -sku.stock.available, actor=staff["gestor"], reason="teste")
    row = _plan_row(client, care)["templates"][0]
    assert row["boxes_possible"] == 0 and row["within_budget"] is False
    assert any("sem estoque" in p for p in row["problems"]) and any(p.startswith("Custo") for p in row["problems"])


def test_closed_kit_can_be_saved(auth, api, tutor, staff, value_on):  # noqa: F811
    _, kit = _kit(auth, api, tutor)
    curation.approve_kit(kit, actor=staff["curador"], note="ok")
    kit = curation.close_kit(kit, actor=staff["curador"])
    assert set(box_templates.create_from_kit(kit, name="Fechado", actor=staff["gestor"]).skus.values_list("pk", flat=True)) == _ids(kit)
    assert auth(staff["gestor"]).get(f"/api/v1/admin/kits/{kit.pk}/").json()["templates"] == []


def test_create_edit_archive_and_delete(auth, api, tutor, staff, value_on):  # noqa: F811
    care, kit = _kit(auth, api, tutor)
    client, ids = auth(staff["gestor"]), sorted(_ids(kit))
    body = {"plan_id": care.pk, "name": "Um", "sku_ids": ids}
    pk = client.post(URL, body, format="json").json()["id"]
    # Nome repetido, mesmos produtos, sem produto e produto de fora do box: não salva.
    assert client.post(URL, {**body, "name": "um", "sku_ids": ids[:1]}, format="json").status_code == 400
    assert "Um" in client.post(URL, {**body, "name": "Dois"}, format="json").content.decode()
    assert client.post(URL, {**body, "name": "Dois", "sku_ids": []}, format="json").status_code == 400
    cats = set().union(*(c for _, _, c in box_templates.slot_rules(care.current_composition())))
    outside = SKU.objects.exclude(product__category__in=cats).first()
    assert client.post(URL, {**body, "name": "Dois", "sku_ids": [outside.pk]}, format="json").status_code == 400
    assert client.post(URL, {"name": "Dois", "sku_ids": ids}, format="json").status_code == 400
    assert BoxTemplate.objects.count() == 1

    # Só parte das vagas: salva, mas avisa o que falta.
    assert client.patch(f"{URL}{pk}/", {"name": "Novo", "sku_ids": ids[:1]}, format="json").status_code == 200
    row = _plan_row(client, care)["templates"][0]
    assert row["name"] == "Novo" and row["boxes_possible"] == 0 and any("vaga" in p for p in row["problems"])
    assert client.patch(f"{URL}{pk}/", {"is_active": False}, format="json").status_code == 200
    assert client.get(f"/api/v1/admin/kits/{kit.pk}/").json()["templates"] == []
    assert client.delete(f"{URL}{pk}/").status_code == 204
    assert not BoxTemplate.objects.exists()


def test_apply_swaps_the_content_and_keeps_history(auth, api, tutor, staff, value_on):  # noqa: F811
    care, kit = _kit(auth, api, tutor, monthly=3000)
    before, wanted = _ids(kit), _alternative(kit)
    template = box_templates.create(care, name="Outro", sku_ids=wanted, actor=staff["curador"])
    client = auth(staff["operacao"])
    option = client.get(f"/api/v1/admin/kits/{kit.pk}/").json()["templates"][0]
    assert option["blocks"] == [] and {i["sku_id"] for i in option["items"]} == set(wanted)
    res = client.post(f"/api/v1/admin/kits/{kit.pk}/apply-template/", {"template_id": template.pk}, format="json")
    assert res.status_code == 200, res.content
    kit.refresh_from_db()
    assert _ids(kit) == set(wanted) and kit.box_template == template
    removed = kit.lines.filter(status=KitLine.Status.REMOVED)
    assert {line.sku_id for line in removed} == before - set(wanted)
    assert {line.slot_id for line in kit.active_lines} == {line.pk for line in kit.composition.ordered_lines()}
    assert curation.validate_kit(kit) == []
    assert client.get(f"/api/v1/admin/kits/{kit.pk}/").json()["template"] == "Outro"
    # Aplicar de novo não duplica nada.
    box_templates.apply(kit, template, actor=staff["curador"])
    assert kit.active_lines.count() == len(wanted)

    # Segue o fluxo normal até reservar o estoque, e o modelo pode ser apagado depois.
    curation.approve_kit(kit, actor=staff["curador"], note="ok")
    closed = curation.close_kit(kit, actor=staff["curador"])
    assert closed.snapshot["box_template"] == "Outro"
    assert _plan_row(client, care)["templates"][0]["times_used"] == 1
    box_templates.delete(template, actor=staff["curador"])
    closed.refresh_from_db()
    assert closed.box_template is None and _ids(closed) == set(wanted)
    with pytest.raises(DomainError):  # fechado não aceita modelo
        box_templates.apply(closed, box_templates.create_from_kit(closed, name="X", actor=staff["curador"]),
                            actor=staff["curador"])


def test_apply_is_all_or_nothing(auth, api, tutor, staff, value_on):  # noqa: F811
    care, kit = _kit(auth, api, tutor)
    before, wanted = _ids(kit), _alternative(kit)
    template = box_templates.create(care, name="Outro", sku_ids=wanted, actor=staff["curador"])
    sku = SKU.objects.get(pk=next(k for k in wanted if k not in before))
    size = kit.profile_version.data["size"]
    SKU.objects.filter(pk=sku.pk).update(suitable_sizes=[s for s in ("pequeno", "medio", "grande") if s != size])
    client = auth(staff["curador"])
    option = client.get(f"/api/v1/admin/kits/{kit.pk}/").json()["templates"][0]
    assert len(option["blocks"]) == 1 and "porte" in option["blocks"][0]
    res = client.post(f"/api/v1/admin/kits/{kit.pk}/apply-template/", {"template_id": template.pk}, format="json")
    assert res.status_code == 400 and sku.display_name in res.content.decode()
    kit.refresh_from_db()
    assert _ids(kit) == before and kit.box_template is None

    other = Plan.objects.exclude(pk=care.pk).first()
    template.plan = other
    template.save()
    with pytest.raises(DomainError):
        box_templates.apply(kit, template, actor=staff["curador"])


def test_apply_recalculates_the_review(auth, api, tutor, staff, value_on):  # noqa: F811
    care, kit = _kit(auth, api, tutor, monthly=3000)
    template = box_templates.create(care, name="Outro", sku_ids=_alternative(kit), actor=staff["curador"])
    kit.review_reasons = ["Mordedor: sem produto compatível com estoque"]
    kit.save()
    care.current_offer().prices.update(price_cents=600000)
    box_templates.apply(kit, template, actor=staff["curador"])
    kit.refresh_from_db()
    assert kit.status == "needs_review" and any(r.startswith("Valor na loja:") for r in kit.review_reasons)
    assert not any("sem produto compatível" in r for r in kit.review_reasons)
    # Nova sugestão automática não carrega o modelo.
    assert curation.generate_kit(kit.cycle, regenerate=True).box_template is None


def test_automatic_suggestion_ignores_templates(auth, api, tutor, staff, value_on):  # noqa: F811
    care, kit = _kit(auth, api, tutor)
    before = _ids(kit)
    box_templates.create(care, name="Outro", sku_ids=_alternative(kit), actor=staff["curador"])
    assert _ids(curation.generate_kit(kit.cycle, regenerate=True)) == before


def test_archived_product_stays_in_the_template_as_a_warning(auth, api, tutor, staff, value_on):  # noqa: F811
    care, kit = _kit(auth, api, tutor)
    template = box_templates.create_from_kit(kit, name="A", actor=staff["gestor"])
    product = template.skus.first().product
    assert auth(staff["gestor"]).delete(f"/api/v1/admin/products/{product.pk}/").json()["result"] == "archived"
    row = _plan_row(auth(staff["gestor"]), care)["templates"][0]
    assert len(row["items"]) == kit.active_lines.count() and row["boxes_possible"] == 0
    assert any("produto inativo" in p for p in row["problems"])


def test_roles(auth, api, tutor, staff, value_on):  # noqa: F811
    care, kit = _kit(auth, api, tutor)
    body = {"kit_id": kit.pk, "name": "A"}
    assert auth(staff["operacao"]).post(URL, body, format="json").status_code == 403
    assert auth(staff["financeiro"]).get(URL).json()["can_edit"] is False
    assert auth(staff["atendimento"]).get(URL).status_code == 403
    assert auth(tutor).get(URL).status_code == 403
    pk = auth(staff["curador"]).post(URL, body, format="json").json()["id"]
    assert auth(staff["operacao"]).delete(f"{URL}{pk}/").status_code == 403
    assert auth(staff["financeiro"]).post(f"/api/v1/admin/kits/{kit.pk}/apply-template/", {"template_id": pk},
                                          format="json").status_code == 403
