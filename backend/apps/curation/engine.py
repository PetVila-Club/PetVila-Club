"""
Motor de sugestão por regras (CUR-01/03). Determinístico: mesmas entradas e mesma
versão de regras produzem o mesmo resultado. A decisão final é sempre humana.

Cada vaga da composição do box é preenchida por SKUs das categorias elegíveis da vaga.

Ordem das regras:
  1. Bloqueios: SKU inativo, Originals suspensos, refrigeração não homologada, restrição declarada,
     porte, intensidade da mordida e fase de vida inadequados.
  2. Informação desconhecida não equivale a compatível: o SKU vai para revisão e não é escolhido.
  3. Sem estoque disponível: rejeitado.
  4. Pontuação: produto escolhido para o box no /admin a partir do estoque (+10), preferências (+3 cada), temperamento indicado (+2) ou não indicado (-2), repetição para o cão
     na janela (-6), repetição na casa na janela (-2). Desempate por menor custo e depois por código.
  5. Teto interno de custo do box: se a melhor seleção passa do teto, as vagas mais caras são refeitas
     priorizando custo; se ainda passar, o kit vai para revisão.
  6. Composição pelo valor (22/12/2026, regra ligada em Financeiro › Preço dos boxes): em vez da quantidade da vaga,
     a caixa recebe itens até a soma deles na loja chegar ao preço do box no Mensal. Ver `value_fill`.
  7. Condição de saúde declarada: o kit sempre vai para revisão humana (sem regra clínica).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from apps.catalog.models import BOX_PURPOSES, SKU, life_stage_for

from . import value_fill

ENGINE_VERSION = "regras-3.0"
WEIGHTS = {"chosen": 10, "preference": 3, "temperament": 2, "repeat_dog": -6, "repeat_household": -2}


@dataclass(frozen=True)
class Compat:
    status: str  # ok | blocked | unknown
    reason: str = ""


def profile_age(profile: dict) -> int | None:
    birth = profile.get("birth_date")
    if birth:
        b = date.fromisoformat(birth)
        today = date.today()
        return today.year - b.year - ((today.month, today.day) < (b.month, b.day))
    return profile.get("estimated_age_years")


def check_compatibility(sku: SKU, profile: dict) -> Compat:
    from apps.catalog.originals import sku_blocked

    if not sku.is_active or not sku.product.is_active:
        return Compat("blocked", "SKU inativo")
    if sku_blocked(sku):
        return Compat("blocked", "PetVila Originals suspensos")
    if sku.requires_refrigeration:
        return Compat("blocked", "exige refrigeração (cadeia não homologada)")
    contains = {t.code for t in sku.contains.all()}
    hit = sorted(contains & set(profile.get("restrictions") or []))
    if hit:
        return Compat("blocked", "contém " + ", ".join(hit) + " (restrição declarada)")
    missing = sku.missing_box_data()
    if missing:
        return Compat("unknown", "cadastro incompleto, falta " + " e ".join(missing))
    size = profile.get("size")
    if not size:
        return Compat("unknown", "porte do cão não informado")
    if size not in sku.suitable_sizes:
        return Compat("blocked", f"não indicado para porte {size}")
    bite = profile.get("bite_intensity")
    if bite and sku.suitable_bite and bite not in sku.suitable_bite:
        return Compat("blocked", f"não indicado para mordida {bite}")
    stage = life_stage_for(profile_age(profile))
    if stage and sku.suitable_life_stages and stage not in sku.suitable_life_stages:
        return Compat("blocked", f"não indicado para a fase {stage}")
    return Compat("ok")


def group_key(plan_code: str, profile: dict) -> str:
    restrictions = "+".join(sorted(profile.get("restrictions") or [])) or "sem-restricao"
    return f"{plan_code}|{profile.get('size') or 'sem-porte'}|{restrictions}"


def _evaluate(candidates: list[SKU], profile: dict, history_dog: set[int], history_household: set[int],
              stock: dict[int, int], chosen: set[int] | frozenset = frozenset()) -> tuple[list[dict], list[dict]]:
    preferences = set(profile.get("preferences") or [])
    temperament = profile.get("temperament")
    evaluated, rejected = [], []
    for sku in sorted(candidates, key=lambda s: s.code):
        compat = check_compatibility(sku, profile)
        if compat.status != "ok":
            rejected.append({"sku": sku.code, "name": sku.display_name, "reason": compat.reason, "kind": compat.status,
                             "missing": sku.missing_box_data() if compat.status == "unknown" else []})
            continue
        available = stock.get(sku.pk, 0)
        if available <= 0:
            rejected.append({"sku": sku.code, "name": sku.display_name, "reason": "sem estoque disponível",
                             "kind": "stock"})
            continue
        matched = sorted({t.code for t in sku.contains.all()} & preferences)
        score = WEIGHTS["preference"] * len(matched)
        notes = [f"preferência: {', '.join(matched)}"] if matched else []
        if sku.pk in chosen:
            score += WEIGHTS["chosen"]
            notes.insert(0, "escolhido para o box (estoque)")
        if temperament and sku.suitable_temperaments:
            if temperament in sku.suitable_temperaments:
                score += WEIGHTS["temperament"]
                notes.append(f"indicado para temperamento {temperament}")
            else:
                score -= WEIGHTS["temperament"]
        if sku.pk in history_dog:
            score += WEIGHTS["repeat_dog"]
            notes.append("já entregue a este cão na janela de variedade")
        elif sku.pk in history_household:
            score += WEIGHTS["repeat_household"]
            notes.append("já entregue a outro cão da casa na janela")
        evaluated.append({"sku": sku, "score": score, "notes": notes, "available": available})
    return evaluated, rejected


def _allocate(evaluated: list[dict], quantity: int, *, prefer_cost: bool) -> tuple[dict[int, int], int]:
    if prefer_cost:
        order = sorted(evaluated, key=lambda e: (e["sku"].cost_cents, -e["score"], e["sku"].code))
    else:
        order = sorted(evaluated, key=lambda e: (-e["score"], e["sku"].cost_cents, e["sku"].code))
    allocation: dict[int, int] = {}
    remaining = quantity
    # Primeiro, SKUs distintos; depois completa com unidades extras dos melhores, respeitando o estoque.
    for entry in order:
        if remaining == 0:
            break
        allocation[entry["sku"].pk] = 1
        remaining -= 1
    idx = 0
    while remaining > 0 and order:
        entry = order[idx % len(order)]
        pk = entry["sku"].pk
        if allocation.get(pk, 0) < entry["available"]:
            allocation[pk] = allocation.get(pk, 0) + 1
            remaining -= 1
        idx += 1
        if idx > len(order) * (quantity + 1):
            break
    return allocation, remaining


def health_reason(profile: dict) -> str:
    return ("Condição de saúde declarada (" + ", ".join(profile["health_conditions"]) + "): revisão humana obrigatória. "
            "A PetVila não faz recomendação clínica.")


def incomplete_dog_reason(missing: list[str]) -> str:
    return "Cadastro do cão incompleto: " + ", ".join(missing)


def _listed(items: list[str], limit: int = 3) -> str:
    extra = len(items) - limit
    return "; ".join(items[:limit]) + (f"; e mais {extra}" if extra > 0 else "")


def _why_empty(name: str, rejected: list[dict]) -> list[str]:
    """Por que os produtos da vaga ficaram de fora, com o nome de cada um e o que falta."""
    if not rejected:
        return [f"{name}: nenhum outro produto cadastrado para esta vaga"]
    out = []
    incomplete = [f"{r['name']} (falta {' e '.join(r['missing'])})" for r in rejected if r.get("missing")]
    if incomplete:
        out.append(f"{name}: completar “Indicação para o box” em Produtos e estoque: {_listed(incomplete)}")
    no_stock = [r["name"] for r in rejected if r["kind"] == "stock"]
    if no_stock:
        out.append(f"{name}: sem estoque: {_listed(no_stock)}")
    others = [f"{r['name']} ({r['reason']})" for r in rejected if r["kind"] != "stock" and not r.get("missing")]
    if others:
        out.append(f"{name}: não serve para este cão ou box: {_listed(others)}")
    return out


def _slot_result(line, evaluated, rejected, history_dog, *, prefer_cost=False) -> dict:
    allocation, remaining = _allocate(evaluated, line.quantity, prefer_cost=prefer_cost)
    name = line.display_name
    review = []
    if remaining > 0:
        review.append(f"{name}: faltam {remaining} unidade(s) sem candidato compatível com estoque")
    chosen = [e for e in evaluated if e["sku"].pk in allocation]
    if chosen and all(e["sku"].pk in history_dog for e in chosen) and line.quantity > 0:
        review.append(f"{name}: só há SKU repetido para este cão; aprovar ou substituir")
    if remaining > 0:
        review.extend(_why_empty(name, rejected))
    return _slot_payload(line, evaluated, rejected, allocation, review)


def _slot_payload(line, evaluated, rejected, allocation: dict[int, int], review: list[str]) -> dict:
    chosen = [e for e in evaluated if e["sku"].pk in allocation]
    costs = {e["sku"].pk: e["sku"].cost_cents for e in evaluated}
    return {
        "category": line.key,
        "slot_id": line.pk,
        "slot": line.display_name,
        "quantity": line.quantity,
        "lines": [(pk, qty) for pk, qty in allocation.items()],
        "cost_cents": sum(costs[pk] * qty for pk, qty in allocation.items()),
        "score": sum(e["score"] * allocation[e["sku"].pk] for e in chosen),
        "candidates": [
            {"sku": e["sku"].code, "score": e["score"], "notes": e["notes"], "chosen_units": allocation.get(e["sku"].pk, 0)}
            for e in evaluated
        ],
        "rejected": rejected,
        "review": review,
        "_evaluated": evaluated,
    }


def _value_slots(slots: list[tuple], history_dog: set[int], limits) -> tuple[list[dict], list[str], dict]:
    """Preenche as vagas pelo valor na loja. `slots`: (vaga, avaliados, recusados). Devolve vagas, avisos e o resumo."""
    items = {i: [value_fill.Item(e["sku"].pk, value_fill.sku_price(e["sku"]), e["sku"].cost_cents, e["score"],
                                 e["sku"].product.category_id) for e in evaluated]
             for i, (_, evaluated, _) in enumerate(slots)}
    box = value_fill.fill(items, limits)
    picks = box.by_slot() if box else {}
    out = []
    for i, (line, evaluated, rejected) in enumerate(slots):
        chosen = [e for e in evaluated if e["sku"].pk in picks.get(i, [])]
        review = []
        if not chosen:
            review = [f"{line.display_name}: sem produto compatível com estoque", *_why_empty(line.display_name, rejected)]
        elif all(e["sku"].pk in history_dog for e in chosen):
            review = [f"{line.display_name}: só há SKU repetido para este cão; aprovar ou substituir"]
        out.append(_slot_payload(line, evaluated, rejected, {e["sku"].pk: 1 for e in chosen}, review)
                   | {"quantity": len(chosen)})
    value, cost = (box.value_cents, box.cost_cents) if box else (0, 0)
    status = box.status if box else "short"
    review = []
    if status == "short":
        review.append(value_fill.short_reason(value, limits.target_cents))
    elif status == "over_value":
        review.append(f"A caixa vale {value_fill.money(value)} na loja, acima da folga da regra (até "
                      f"{value_fill.money(limits.max_value_cents)}): não há combinação mais justa com o estoque de hoje")
    if limits.max_cost_cents is not None and cost > limits.max_cost_cents:
        review.append(f"Custo dos itens {value_fill.money(cost)} acima do limite de {value_fill.money(limits.max_cost_cents)} "
                      "que ainda deixa a trava por caixa: confira antes de aprovar")
    return out, review, {"value_cents": value, "target_cents": limits.target_cents, "status": status,
                         "max_value_cents": limits.max_value_cents, "max_cost_cents": limits.max_cost_cents,
                         "max_items": limits.max_items}


def suggest(*, profile: dict, composition, kit_models: list, history_dog: set[int], history_household: set[int],
            stock: dict[int, int], max_cost_cents: int | None = None, limits=None) -> dict:
    """`limits` (value_fill.Limits) liga a composição pelo valor; sem ele, vale a quantidade de cada vaga."""
    lines = [line for line in composition.ordered_lines() if line.quantity > 0]
    options = kit_models or [None]
    results = []
    for model in sorted(options, key=lambda m: m.pk if m else 0):
        pool = set(model.skus.values_list("pk", flat=True)) if model else set()
        slots, pending = [], []
        for line in lines:
            candidates = list(
                SKU.objects.filter(product__category__in=line.matching_category_ids(), is_active=True,
                                   purpose__in=BOX_PURPOSES)
                .select_related("product").prefetch_related("contains")
            )
            in_pool = [s for s in candidates if s.pk in pool]
            if in_pool:
                candidates = in_pool
            chosen = set(line.skus.values_list("pk", flat=True)) if line.pk else set()
            evaluated, rejected = _evaluate(candidates, profile, history_dog, history_household, stock, chosen)
            if limits is not None:
                pending.append((line, evaluated, rejected))
            else:
                slots.append(_slot_result(line, evaluated, rejected, history_dog))
        value = None
        extra: list[str] = []
        if limits is not None:
            slots, extra, value = _value_slots(pending, history_dog, limits)
        review = [r for c in slots for r in c["review"]] + extra
        total_cost = sum(c["cost_cents"] for c in slots)
        if limits is None and max_cost_cents and total_cost > max_cost_cents:
            # Refaz as vagas mais caras priorizando custo até caber no teto.
            for idx in sorted(range(len(slots)), key=lambda i: -slots[i]["cost_cents"]):
                if total_cost <= max_cost_cents:
                    break
                slot = slots[idx]
                cheaper = _slot_result(lines[idx], slot["_evaluated"], slot["rejected"], history_dog, prefer_cost=True)
                if cheaper["cost_cents"] < slot["cost_cents"]:
                    total_cost += cheaper["cost_cents"] - slot["cost_cents"]
                    slots[idx] = cheaper
            review = [r for c in slots for r in c["review"]]
            if total_cost > max_cost_cents:
                review.append("Custo da seleção acima do teto interno do box: exige aprovação do Gestor com justificativa")
        for slot in slots:
            slot.pop("_evaluated", None)
        results.append({
            "kit_model_id": model.pk if model else None,
            "kit_model": model.name if model else None,
            "score": sum(c["score"] for c in slots),
            "cost_cents": total_cost,
            "review": review,
            "categories": slots,
            "value": value,
        })
    results.sort(key=lambda r: (len(r["review"]) > 0, -r["score"], r["kit_model_id"] or 0))
    best = results[0]
    review = list(best["review"])
    if profile.get("health_conditions"):
        review.insert(0, health_reason(profile))
    return {
        "engine_version": ENGINE_VERSION,
        "weights": WEIGHTS,
        "chosen_model_id": best["kit_model_id"],
        "options": [{"kit_model": r["kit_model"], "score": r["score"], "review": r["review"]} for r in results],
        "categories": best["categories"],
        "mode": "value" if limits is not None else "quantity",
        "value": best["value"],
        "cost_cents": best["cost_cents"],
        "max_cost_cents": max_cost_cents,
        "review": review,
    }
