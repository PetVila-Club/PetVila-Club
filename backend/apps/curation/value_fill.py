"""Composição do box pelo valor na loja (Felipe, 22/12/2026).

O box não tem mais uma quantidade fixa de itens: ele recebe itens até a soma deles, comprados avulso na loja, chegar
pelo menos ao preço do box no Mensal. No Mensal empata; nas modalidades mais longas o assinante paga menos pelo mesmo
conteúdo.

Este módulo só escolhe itens, sem banco: recebe os candidatos de cada vaga e devolve a melhor combinação.

- cada vaga com produto disponível entra com pelo menos um item, e nenhum produto se repete na caixa;
- a soma fica entre a meta e a meta + folga, o custo cabe no limite do box e a caixa não passa do máximo de itens;
- entre as combinações que cabem, vence a mais adequada ao cão (pontuação da curadoria), depois a mais variada
  (sem três produtos da mesma categoria, se der) e, por último, a de menor custo;
- sem combinação que caiba, devolve a mais próxima e diz o que faltou, para a curadoria decidir.

Exclusivo do box não tem preço na loja: pode entrar, mas não soma (conta como brinde).
"""

from __future__ import annotations

from dataclasses import dataclass

BUCKET = 50  # combinações com soma a menos de R$ 0,50 uma da outra competem entre si (a soma guardada é exata)
VARIETY_PENALTY = 2  # peso de cada produto a mais da mesma categoria na vaga (preferência do cão vale 3)
REASON_PREFIX = "Valor na loja:"


@dataclass(frozen=True)
class Item:
    sku_id: int
    value_cents: int  # preço para quem compra avulso hoje; 0 = sem preço na loja
    cost_cents: int
    score: int = 0
    group: int = 0  # categoria do produto


@dataclass(frozen=True)
class Limits:
    target_cents: int
    max_value_cents: int
    max_items: int
    max_cost_cents: int | None = None


@dataclass(frozen=True)
class Result:
    picks: tuple[tuple[int, int], ...]  # (vaga, sku_id), na ordem das vagas
    value_cents: int
    cost_cents: int
    status: str  # ok | over_cost | over_value | short

    def by_slot(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for slot, sku in self.picks:
            out.setdefault(slot, []).append(sku)
        return out


def counted_price(row: dict) -> int:
    """Quanto o produto vale na conta: o preço que um visitante paga hoje na loja (com promoção vigente, se houver).
    Exclusivo do box e exclusivo para membros não estão à venda para ele e valem 0."""
    from apps.backoffice.box_advantage import product_prices

    return product_prices(row, promo_active=row.get("promo_active"), member_on=False)["promo"] or 0


def sku_price(sku) -> int:
    return counted_price({"purpose": sku.purpose, "price_cents": sku.price_cents, "member_price_cents": None,
                          "promo_price_cents": sku.promo_price_cents, "promo_active": sku.promo_active()})


def _unique(slots: dict[int, list[Item]]) -> dict[int, list[Item]]:
    """Produto que cabe em duas vagas fica só na que tem menos opções, para não ir duas vezes na caixa."""
    order = sorted(slots, key=lambda s: len(slots[s]))
    seen: set[int] = set()
    kept = {}
    for s in order:
        kept[s] = [i for i in slots[s] if i.sku_id not in seen]
        seen |= {i.sku_id for i in kept[s]}
    return {s: kept[s] for s in slots}


def _states(slots: dict[int, list[Item]], *, max_items: int, max_value: int | None, max_cost: int | None) -> list[tuple]:
    """Melhores combinações por (nº de itens, faixa de valor): (penalidade, custo, −valor, itens)."""
    states: dict[tuple[int, int], tuple] = {(0, 0): (0, 0, 0, ())}
    for slot, items in slots.items():
        best = max(i.score for i in items)
        groups: dict[int, list[Item]] = {}
        for item in sorted(items, key=lambda i: (i.group, i.sku_id)):
            groups.setdefault(item.group, []).append(item)
        without, filled = states, {}  # combinações sem item desta vaga / já com pelo menos um
        for members in groups.values():
            # levels[g] = combinações com g produtos desta categoria.
            levels: list[dict] = [{}]
            for item in members:
                for g in range(len(levels) - 1, -1, -1):
                    sources = (without, filled) if g == 0 else (levels[g],)
                    if g + 1 >= len(levels):
                        levels.append({})
                    into = levels[g + 1]
                    step = best - item.score + VARIETY_PENALTY * g
                    for source in sources:
                        for (n, _), (pen, cost, neg, picks) in source.items():
                            value, total = item.value_cents - neg, cost + item.cost_cents
                            if n >= max_items or (max_value is not None and value > max_value) or \
                                    (max_cost is not None and total > max_cost):
                                continue
                            key = (n + 1, value // BUCKET)
                            cand = (pen + step, total, -value, picks + ((slot, item.sku_id),))
                            if key not in into or cand[:3] < into[key][:3]:
                                into[key] = cand
            merged = dict(filled)
            for level in levels[1:]:
                for key, cand in level.items():
                    if key not in merged or cand[:3] < merged[key][:3]:
                        merged[key] = cand
            filled = merged
        states = filled
    return list(states.values())


def _result(state: tuple, status: str) -> Result:
    return Result(picks=state[3], value_cents=-state[2], cost_cents=state[1], status=status)


def fill(slots: dict[int, list[Item]], limits: Limits, *, strict: bool = False) -> Result | None:
    """A melhor caixa com estes candidatos. `strict` só aceita a que cumpre tudo (usado para contar boxes possíveis).

    Vaga sem candidato fica de fora da conta (quem chama avisa). None = nenhum item (ou nada que caiba, em `strict`).
    """
    slots = _unique({s: items for s, items in slots.items() if items})
    slots = {s: items for s, items in slots.items() if items}
    if not slots:
        return None

    def reach(states):
        return [s for s in states if -s[2] >= limits.target_cents]

    max_items = max(limits.max_items, len(slots))
    ok = reach(_states(slots, max_items=max_items, max_value=limits.max_value_cents, max_cost=limits.max_cost_cents))
    if ok:
        return _result(min(ok, key=lambda s: s[:3]), "ok")
    if strict:
        return None
    if limits.max_cost_cents is not None:
        ok = reach(_states(slots, max_items=max_items, max_value=limits.max_value_cents, max_cost=None))
        if ok:  # cabe no valor, mas custa mais que o limite: a mais barata
            return _result(min(ok, key=lambda s: (s[1], s[0], s[2])), "over_cost")
    free = _states(slots, max_items=max_items, max_value=None, max_cost=None)
    ok = reach(free)
    if ok:  # só dá passando da folga: a que passa menos
        return _result(min(ok, key=lambda s: (-s[2], s[1])), "over_value")
    return _result(min(free, key=lambda s: (s[2], s[1])), "short")


def simulate(slots: dict[int, list[Item]], stock: dict[int, int], limits: Limits, *, limit: int = 60) -> list[Result]:
    """Monta caixas em sequência até o estoque não alcançar mais a regra. Serve para contar quantas dá para montar e
    para a média de custo: a primeira caixa sai com os itens de melhor custo, as seguintes com o que sobra."""
    left = dict(stock)
    out: list[Result] = []
    while len(out) < limit:
        avail = {s: [i for i in items if left.get(i.sku_id, 0) > 0] for s, items in slots.items()}
        if not all(avail.values()):
            break
        box = fill(avail, limits, strict=True)
        if box is None:
            break
        out.append(box)
        for _, sku in box.picks:
            left[sku] -= 1
    return out


def money(cents: int) -> str:
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def short_reason(value_cents: int, target_cents: int) -> str:
    return (f"{REASON_PREFIX} os itens somam {money(value_cents)} e o box precisa de {money(target_cents)}. Faltam "
            f"{money(target_cents - value_cents)}: inclua ou troque um item em “Ver e trocar itens”")
