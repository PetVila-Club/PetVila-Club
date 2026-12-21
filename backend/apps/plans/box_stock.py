"""Montagem do box a partir do estoque da loja (13/12/2026).

Todo item de box sai do estoque de produtos da loja. Para cada vaga da composição, este módulo lista os produtos
das categorias da vaga com o saldo disponível (físico menos reservado), o custo e o preço, e marca os que o time
escolheu para o box no /admin. A partir disso calcula:

- quantos boxes o estoque de hoje consegue montar (a vaga mais apertada manda);
- o custo estimado do box: média dos escolhidos com estoque; sem escolha, média dos produtos com estoque; sem
  estoque, média do cadastro (sinalizado). É o custo que o Preço dos boxes usa enquanto não há kits fechados.

A baixa de estoque continua onde já estava: a curadoria reserva ao fechar o kit e a expedição dá a saída.
"""

from __future__ import annotations

from apps.catalog.models import SKU


def _round(v: float) -> int:
    return int(v + 0.5)


def _candidates(line):
    from apps.catalog.originals import hide_products

    from apps.catalog.models import BOX_PURPOSES

    qs = SKU.objects.filter(product__category__in=line.matching_category_ids(), is_active=True, product__is_active=True,
                            purpose__in=BOX_PURPOSES)
    return hide_products(qs, "product__").select_related("product", "product__category", "stock")


def clean_planned(raw) -> dict[int, int]:
    """Distribuição planejada {sku_id: unidades}, só com unidades positivas."""
    out = {}
    for k, v in (raw or {}).items():
        try:
            sku, units = int(k), int(v or 0)
        except (TypeError, ValueError):
            continue
        if units > 0:
            out[sku] = units
    return out


def line_stock(line, *, chosen: list[int] | None = None, planned: dict | None = None,
               budget_cents: int | None | bool = False) -> dict:
    """Retrato de uma vaga. `chosen`, `planned` e `budget_cents` simulam uma edição sem gravar (False = o gravado)."""
    if chosen is None:
        chosen = set(line.skus.values_list("pk", flat=True)) if line.pk else set()
    else:
        chosen = {int(x) for x in chosen}
    rows = []
    for sku in _candidates(line):
        level = getattr(sku, "stock", None)
        rows.append({
            "sku_id": sku.pk, "code": sku.code, "name": sku.display_name, "category": sku.product.category.name,
            "available": level.available if level else 0, "reserved": level.reserved if level else 0,
            "cost_cents": sku.cost_cents, "price_cents": sku.price_cents, "weight_g": sku.weight_g,
            "member_price_cents": sku.member_price_cents, "purpose": sku.purpose,
            "chosen": sku.pk in chosen,
            "profile_ready": bool(sku.attributes_complete and sku.suitable_sizes),
        })
    rows.sort(key=lambda r: (not r["chosen"], r["available"] <= 0, r["name"]))
    in_stock = [r for r in rows if r["available"] > 0]
    chosen_in_stock = [r for r in in_stock if r["chosen"]]
    basis_rows, basis = chosen_in_stock, "chosen"
    if not basis_rows:
        basis_rows, basis = in_stock, "stock"
    if not basis_rows:
        basis_rows, basis = [r for r in rows if r["cost_cents"]], "catalog"
    if not basis_rows:
        basis = "none"
    qty = max(0, line.quantity)
    unit = _round(sum(r["cost_cents"] for r in basis_rows) / len(basis_rows)) if basis_rows else None
    # Peso com embalagem: média da mesma base do custo, só entre os produtos com peso cadastrado.
    weighed = [r["weight_g"] for r in (basis_rows or rows) if r["weight_g"]]
    unit_weight = _round(sum(weighed) / len(weighed)) if weighed else None
    pool = chosen_in_stock or in_stock
    units = sum(r["available"] for r in pool)
    by_id = {r["sku_id"]: r for r in rows}
    plan_units = {k: v for k, v in clean_planned(line.planned_units if planned is None else planned).items() if k in by_id}
    planned_total = sum(plan_units.values())
    planned_unit = None
    if planned_total and all(by_id[k]["cost_cents"] for k in plan_units):
        planned_unit = _round(sum(by_id[k]["cost_cents"] * u for k, u in plan_units.items()) / planned_total)
    return {
        "line_id": line.pk, "label": line.display_name, "quantity": qty, "basis_sku_ids": [r["sku_id"] for r in basis_rows],
        "categories": [c.name for c in line.categories()],
        "products": rows, "chosen": sorted(chosen),
        "in_stock": len(in_stock), "units_available": units,
        "boxes_possible": units // qty if qty else None,
        "cost_basis": basis, "unit_cost_cents": unit, "cost_cents": unit * qty if unit is not None else None,
        "unit_weight_g": unit_weight, "weight_g": unit_weight * qty if unit_weight is not None else None,
        "chosen_out_of_stock": [r["name"] for r in rows if r["chosen"] and r["available"] <= 0],
        "budget_cents": line.budget_cents if budget_cents is False else budget_cents,
        "planned": {str(k): v for k, v in plan_units.items()}, "planned_units": planned_total,
        # Média ponderada pela distribuição planejada (custo de uma unidade da vaga) ou nada, sem distribuição.
        "planned_unit_cost_cents": planned_unit,
        "planned_cost_cents": planned_unit * qty if planned_unit is not None else None,
    }


BASIS_LABEL = {
    "chosen": "produtos escolhidos com estoque",
    "stock": "média dos produtos em estoque",
    "catalog": "sem estoque: média do cadastro",
    "none": "sem produto",
}


def composition_stock(composition, *, choices: dict | None = None, planned: dict | None = None,
                      budgets: dict | None = None) -> dict:
    """Retrato do estoque para montar o box desta composição. `choices`, `planned` e `budgets` (por id de vaga)
    simulam uma edição sem gravar: a tela recalcula os indicadores enquanto a curadoria escolhe."""
    def pick(src, line):
        if src is None:
            return None
        key = str(line.pk)
        return src.get(key, src.get(line.pk)) if (key in src or line.pk in src) else None

    def budget(line):
        if budgets is None or not (str(line.pk) in budgets or line.pk in budgets):
            return False
        raw = budgets.get(str(line.pk), budgets.get(line.pk))
        return int(raw) if raw not in (None, "") else None

    lines = [line_stock(line, chosen=pick(choices, line), planned=pick(planned, line), budget_cents=budget(line))
             for line in composition.ordered_lines()]
    counted = [line for line in lines if line["quantity"]]
    possible = [line["boxes_possible"] for line in counted]
    cost = sum(line["cost_cents"] or 0 for line in counted)
    missing = [line["label"] for line in counted if line["cost_cents"] is None]
    plan = composition.plan
    return {
        "composition_id": composition.pk, "version": composition.version, "status": composition.status,
        "plan_id": plan.pk, "plan": plan.name, "max_cost_cents": plan.max_cost_cents,
        "lines": lines,
        "boxes_possible": min(possible) if possible else 0,
        "bottleneck": min(counted, key=lambda r: r["boxes_possible"])["label"] if counted else None,
        "estimated_cost_cents": cost if counted and not missing else (cost or None),
        "lines_without_product": missing,
        "items_weight_g": sum(line["weight_g"] or 0 for line in counted) or None,
        "lines_without_weight": [line["label"] for line in counted if line["weight_g"] is None],
        "from_stock": all(line["cost_basis"] in ("chosen", "stock") for line in counted) if counted else False,
        "basis_labels": BASIS_LABEL,
    }


def estimated_box_cost(plan) -> int | None:
    """Custo do box pelo estoque (composição vigente). None sem composição ou sem nenhum produto."""
    comp = plan.current_composition()
    if comp is None:
        return None
    data = composition_stock(comp)
    return data["estimated_cost_cents"]


def set_chosen_products(composition, choices: dict[int, list[int]], actor) -> dict:
    """Grava os produtos do estoque escolhidos para cada vaga. Vale em rascunho e na composição publicada:
    é a seleção operacional do mês, não muda as vagas prometidas (essas seguem o fluxo de versão)."""
    from django.db import transaction

    from apps.core.exceptions import DomainError
    from apps.core.services import audit

    if composition.status == "archived":
        raise DomainError("Composição arquivada não pode ser alterada.")
    lines = {line.pk: line for line in composition.ordered_lines()}
    changes = {}
    with transaction.atomic():
        for raw_id, sku_ids in choices.items():
            line = lines.get(int(raw_id))
            if line is None:
                raise DomainError("Vaga não encontrada nesta composição.")
            ids = {int(x) for x in sku_ids or []}
            valid = set(_candidates(line).filter(pk__in=ids).values_list("pk", flat=True))
            if ids - valid:
                raise DomainError(f"“{line.display_name}”: só entram produtos ativos das categorias da vaga.")
            before = sorted(line.skus.values_list("pk", flat=True))
            line.skus.set(valid)
            if before != sorted(valid):
                changes[line.display_name] = {"antes": before, "depois": sorted(valid)}
        if changes:
            audit(actor, "box_products_chosen", composition, changes=changes)
    return composition_stock(composition)


def save_finance_inputs(composition, *, budgets: dict | None = None, planned: dict | None = None, actor) -> None:
    """Grava orçamento por vaga (gestor e financeiro) e distribuição planejada (gestor e curadoria).

    Os dois são referência: não mudam vagas, quantidades prometidas nem a escolha de produtos para o cão.
    O orçamento das vagas, somado, não pode passar do orçamento do box (custo máximo interno do plano)."""
    from django.db import transaction

    from apps.core.exceptions import DomainError
    from apps.core.services import Roles, audit, require_role

    if composition.status == "archived":
        raise DomainError("Composição arquivada não pode ser alterada.")
    lines = {line.pk: line for line in composition.ordered_lines()}
    changes: dict = {}
    with transaction.atomic():
        if budgets is not None:
            require_role(actor, Roles.GESTOR, Roles.FINANCEIRO)
            new = {}
            for raw_id, value in budgets.items():
                line = lines.get(int(raw_id))
                if line is None:
                    raise DomainError("Vaga não encontrada nesta composição.")
                cents = None if value in (None, "") else int(value)
                if cents is not None and cents < 0:
                    raise DomainError(f"“{line.display_name}”: orçamento não pode ser negativo.")
                new[line.pk] = cents
            total = sum(v or 0 for pk, v in {**{pk: ln.budget_cents for pk, ln in lines.items()}, **new}.items())
            cap = composition.plan.max_cost_cents
            if cap and total > cap:
                raise DomainError(f"A soma das vagas (R$ {total / 100:.2f}) passa do orçamento do box "
                                  f"(R$ {cap / 100:.2f}). Ajuste as vagas ou o orçamento do box.".replace(".", ","))
            for pk, cents in new.items():
                line = lines[pk]
                if line.budget_cents != cents:
                    changes.setdefault("orçamento", {})[line.display_name] = {"antes": line.budget_cents, "depois": cents}
                    line.budget_cents = cents
                    line.save(update_fields=["budget_cents"])
        if planned is not None:
            require_role(actor, Roles.GESTOR, Roles.CURADOR)
            for raw_id, dist in planned.items():
                line = lines.get(int(raw_id))
                if line is None:
                    raise DomainError("Vaga não encontrada nesta composição.")
                dist = clean_planned(dist)
                valid = set(_candidates(line).filter(pk__in=dist).values_list("pk", flat=True))
                if set(dist) - valid:
                    raise DomainError(f"“{line.display_name}”: a distribuição só aceita produtos da vaga.")
                stored = {str(k): v for k, v in dist.items()}
                if (line.planned_units or {}) != stored:
                    changes.setdefault("distribuição", {})[line.display_name] = {"antes": line.planned_units, "depois": stored}
                    line.planned_units = stored
                    line.save(update_fields=["planned_units"])
        if changes:
            audit(actor, "box_composition_finance_changed", composition, changes=changes)
