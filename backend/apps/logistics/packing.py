"""Motor de empacotamento da loja: quais embalagens usar e quanto cada volume pesa e mede.

A mesma regra vale no checkout, na conferência de expedição e no simulador do /admin. Este módulo não fala com o
Melhor Envio: devolve composições possíveis, da melhor para a pior por uma estimativa de custo, e quem cota
(shipping.quote_best) escolhe entre as primeiras pelo frete real.

Algoritmo: "first fit decreasing" em três dimensões com pontos extremos. Os produtos entram do maior para o menor;
cada um é testado, em todas as rotações permitidas, nos cantos livres deixados pelos anteriores, do fundo para o
topo. Uma posição só vale se não houver sobreposição, se couber nas medidas internas, se houver apoio embaixo e se
nada ficar em cima de produto frágil ou não empilhável. É uma heurística: quando diz que cabe, há uma acomodação
concreta; em casos muito justos pode preferir uma embalagem maior.

Medidas em milímetros e pesos em gramas, sempre inteiros. O resultado é determinístico.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from apps.core.services import get_setting

from . import melhorenvio as me

ENGINE_VERSION = 1
MAX_VOLUMES = 30
SUPPORT_RATIO = 0.6  # parte da base que precisa estar apoiada
BLOCK_ABOVE = 12  # mais unidades iguais que isto viram blocos, para o cálculo não ficar lento
CHECK_BUDGET = 1_500_000  # comparações por cálculo; conta operações, não tempo, para o resultado não variar
CUBIC_DIVISOR = 6000  # cm³ por kg, usado só para ordenar as composições antes de cotar
MIN_CUSTOM_MM = (160, 110, 20)
CUSTOM_MARGIN_MM = 10
CUSTOM_MAX_SIDE_MM = 1000
CUSTOM_MAX_WEIGHT_G = 30_000


@dataclass(frozen=True)
class Unit:
    """Uma unidade de um SKU (ou um bloco de unidades iguais encostadas)."""

    sku_id: int
    code: str
    name: str
    weight_g: int
    dims: tuple[int, int, int]  # comprimento, largura, altura
    count: int = 1
    can_rotate: bool = True
    can_stack: bool = True
    protect: bool = False
    own_package: bool = False
    alone: bool = False
    missing: tuple[str, ...] = ()

    @property
    def volume(self) -> int:
        return self.dims[0] * self.dims[1] * self.dims[2]

    def rotations(self, prefer=None) -> list[tuple[int, int, int]]:
        a, b, c = self.dims
        options = [(a, b, c), (b, a, c)]
        if self.can_rotate:
            options += [(a, c, b), (c, a, b), (b, c, a), (c, b, a)]
        return sorted(dict.fromkeys(options), key=prefer) if prefer else list(dict.fromkeys(options))


@dataclass
class Volume:
    kind: str  # package | own | custom
    units: list[Unit]
    dims_mm: tuple[int, int, int]
    package: object | None = None
    package_weight_g: int = 0
    protection_weight_g: int = 0
    package_cost_cents: int = 0
    protection_cost_cents: int = 0

    @property
    def products_weight_g(self) -> int:
        return sum(u.weight_g for u in self.units)

    @property
    def gross_weight_g(self) -> int:
        return self.products_weight_g + self.package_weight_g + self.protection_weight_g

    @property
    def cost_cents(self) -> int:
        return self.package_cost_cents + self.protection_cost_cents

    @property
    def billable_g(self) -> int:
        cubic = self.dims_mm[0] * self.dims_mm[1] * self.dims_mm[2] / 1000 / CUBIC_DIVISOR * 1000
        return max(self.gross_weight_g, math.ceil(cubic))

    def as_dict(self) -> dict:
        items: dict[int, dict] = {}
        for u in self.units:
            row = items.setdefault(u.sku_id, {"sku_id": u.sku_id, "sku_code": u.code, "name": u.name, "quantity": 0})
            row["quantity"] += u.count
        names = {"own": "Embalagem original do produto", "custom": "Sem embalagem definida"}
        return {
            "kind": self.kind, "package_id": self.package.pk if self.package else None,
            "package_code": self.package.code if self.package else "",
            "package_name": self.package.name if self.package else names[self.kind],
            "items": list(items.values()), "products_weight_g": self.products_weight_g,
            "package_weight_g": self.package_weight_g, "protection_weight_g": self.protection_weight_g,
            "gross_weight_g": self.gross_weight_g, "length_cm": self.dims_mm[0] / 10, "width_cm": self.dims_mm[1] / 10,
            "height_cm": self.dims_mm[2] / 10, "package_cost_cents": self.package_cost_cents,
            "protection_cost_cents": self.protection_cost_cents,
        }


@dataclass
class Plan:
    volumes: list[Volume]
    missing: dict[str, list[str]] = field(default_factory=dict)  # SKU sem peso ou medidas → o que falta

    @property
    def packaging_cost_cents(self) -> int:
        return sum(v.cost_cents for v in self.volumes)

    @property
    def score(self) -> tuple:
        """Estimativa em centavos (R$ 15 por volume + R$ 3 por kg taxável + embalagem) para ordenar antes de cotar."""
        cents = sum(1500 + v.billable_g * 3 / 10 + v.cost_cents for v in self.volumes)
        return cents, len(self.volumes), sum(math.prod(v.dims_mm) for v in self.volumes)

    @property
    def estimated(self) -> bool:
        """Usou medida padrão, ou não achou embalagem cadastrada para algum volume."""
        return bool(self.missing) or any(v.kind == "custom" for v in self.volumes)

    def as_dict(self) -> dict:
        volumes = [v.as_dict() for v in self.volumes]
        return {"engine": ENGINE_VERSION, "volumes": volumes, "missing": self.missing, "estimated": self.estimated,
                "products_weight_g": sum(v["products_weight_g"] for v in volumes),
                "packaging_weight_g": sum(v["package_weight_g"] + v["protection_weight_g"] for v in volumes),
                "gross_weight_g": sum(v["gross_weight_g"] for v in volumes),
                "packaging_cost_cents": self.packaging_cost_cents}


# ---------------------------------------------------------------- entrada


def _mm(value) -> int:
    return round(float(value) * 10)


def unit_from_sku(sku) -> Unit:
    missing = tuple(sku.missing_logistics())
    dims = me.FALLBACK_DIMENSIONS_CM if "dimensões" in missing else (sku.length_cm, sku.width_cm, sku.height_cm)
    return Unit(sku_id=sku.pk, code=sku.code, name=sku.display_name, weight_g=sku.weight_g or me.FALLBACK_WEIGHT_G,
                dims=tuple(_mm(d) for d in dims), can_rotate=sku.can_rotate,
                can_stack=sku.can_stack and not sku.is_fragile, protect=sku.is_fragile or sku.needs_protection,
                own_package=sku.ships_in_own_package, alone=sku.ships_alone, missing=missing)


def active_packages() -> list:
    from .models import ShippingPackage

    return list(ShippingPackage.objects.filter(is_active=True).order_by("pk"))


# ---------------------------------------------------------------- acomodação em três dimensões


class _Budget:
    def __init__(self, checks: int = CHECK_BUDGET):
        self.left = checks


def _place(units: list[Unit], box: tuple[int, int, int], max_g: int | None, budget: _Budget,
           grow: bool = False, prefer=None) -> tuple[list[tuple], list[Unit]]:
    """Acomoda o que couber. Devolve ([(x, y, z, l, w, h, unidade)], sobra).

    grow=True ignora as paredes e escolhe, para cada unidade, o canto que deixa o conjunto mais compacto.
    """
    placed: list[tuple] = []
    left: list[Unit] = []
    points = {(0, 0, 0)}
    dead: dict[tuple, set] = {}  # posições que já falharam por espaço: colocar mais produtos não as libera
    weight = 0
    size = [0, 0, 0]
    for unit in units:
        if max_g is not None and weight + unit.weight_g > max_g:
            left.append(unit)
            continue
        rotations = unit.rotations(prefer)
        gone = dead.setdefault((unit.dims, unit.can_rotate), set())
        best = None
        for point in sorted(points, key=lambda p: (p[2], p[1], p[0])):
            if budget.left <= 0:
                break
            x, y, z = point
            for dims in rotations:
                if (point, dims) in gone:
                    continue
                l, w, h = dims
                if x + l > box[0] or y + w > box[1] or z + h > box[2]:
                    gone.add((point, dims))
                    continue
                if grow:
                    new = (max(size[0], x + l), max(size[1], y + w), max(size[2], z + h))
                    rank = (math.prod(new), max(new), sum(new))
                    if best is not None and rank >= best[0]:
                        continue
                budget.left -= len(placed)
                support, blocked, unstable = 0, False, False
                for px, py, pz, pl, pw, ph, other in placed:
                    over_x = min(x + l, px + pl) - max(x, px)
                    over_y = min(y + w, py + pw) - max(y, py)
                    if over_x <= 0 or over_y <= 0:
                        continue
                    if z < pz + ph and pz < z + h:
                        blocked = True
                        break
                    if z >= pz + ph:  # o novo ficaria acima deste
                        if not other.can_stack:
                            blocked = True
                            break
                        if z == pz + ph:
                            support += over_x * over_y
                    elif not unit.can_stack:  # o novo ficaria embaixo de alguém
                        unstable = True
                if blocked:
                    gone.add((point, dims))
                    continue
                if unstable or (z and support < SUPPORT_RATIO * l * w):
                    continue
                best = (rank if grow else (), point, dims)
                if not grow:
                    break
            if best is not None and not grow:
                break
        if best is None:
            left.append(unit)
            continue
        _, (x, y, z), (l, w, h) = best
        placed.append((x, y, z, l, w, h, unit))
        weight += unit.weight_g
        size = [max(size[0], x + l), max(size[1], y + w), max(size[2], z + h)]
        points.discard((x, y, z))
        points |= {(x + l, y, z), (x, y + w, z), (x, y, z + h), (x + l, 0, z), (0, y + w, z), (0, y, z + h),
                   (x, 0, z + h)}
    return placed, left


def _orders(units: list[Unit]) -> list[list[Unit]]:
    """Duas ordens de tentativa. O que não aceita nada em cima entra por último, para ficar no topo."""
    by_volume = sorted(units, key=lambda u: (not u.can_stack, -u.volume, -max(u.dims), u.code))
    by_side = sorted(units, key=lambda u: (not u.can_stack, -max(u.dims), -u.volume, u.code))
    return [by_volume] if by_side == by_volume else [by_volume, by_side]


def _attempts(units: list[Unit]):
    """Combinações de ordem dos produtos e de rotação tentada primeiro. Uma só ordem perde encaixes simples, como dois
    produtos que só cabem lado a lado pela face menor."""
    for prefer in (None, lambda d: (d[0], d[1], d[2]), lambda d: (d[1], d[0], d[2]), lambda d: (d[2], d[0], d[1])):
        for order in _orders(units):
            yield order, prefer


def _protected(units: list[Unit], package) -> bool:
    return package.needs_protection or any(u.protect for u in units)


def _room(package, protected: bool) -> tuple[int, int, int]:
    margin = 2 * _mm(package.protection_clearance_cm) if protected else 0
    return tuple(_mm(d) - margin for d in (package.inner_length_cm, package.inner_width_cm, package.inner_height_cm))


def _limits(units: list[Unit], package) -> tuple[tuple[int, int, int], int]:
    protected = _protected(units, package)
    return _room(package, protected), package.max_weight_g - (package.protection_weight_g if protected else 0)


def fits(units: list[Unit], package, budget: _Budget | None = None) -> bool:
    room, max_g = _limits(units, package)
    if min(room) <= 0 or sum(u.weight_g for u in units) > max_g or sum(u.volume for u in units) > math.prod(room):
        return False
    budget = budget or _Budget()
    return any(not _place(order, room, max_g, budget, prefer=prefer)[1] for order, prefer in _attempts(units))


def _package_volume(units: list[Unit], package) -> Volume:
    protected = _protected(units, package)
    return Volume("package", units, tuple(_mm(d) for d in (package.outer_length_cm, package.outer_width_cm,
                                                          package.outer_height_cm)),
                  package=package, package_weight_g=package.weight_g, package_cost_cents=package.cost_cents,
                  protection_weight_g=package.protection_weight_g if protected else 0,
                  protection_cost_cents=package.protection_cost_cents if protected else 0)


def _own_volume(unit: Unit) -> Volume:
    return Volume("own", [unit], unit.dims)


def _custom_volumes(units: list[Unit], budget: _Budget) -> list[Volume]:
    """Sem embalagem cadastrada que sirva: volume do tamanho do conjunto, com o peso padrão de embalagem."""
    tare = max(0, int(get_setting("packaging_default_tare_g") or 0))
    volumes, left = [], _orders(units)[0]
    while left:
        placed, rest = _place(left, (CUSTOM_MAX_SIDE_MM,) * 3, CUSTOM_MAX_WEIGHT_G, budget, grow=True)
        if not placed:  # maior que o limite, ou cálculo esgotado: um volume só para ele
            unit, rest = left[0], left[1:]
            placed = [(0, 0, 0, *unit.dims, unit)]
        size = [max(p[i] + p[i + 3] for p in placed) + CUSTOM_MARGIN_MM for i in range(3)]
        base = sorted(size[:2], reverse=True)
        dims = tuple(max(a, b) for a, b in zip((*base, size[2]), MIN_CUSTOM_MM))
        volumes.append(Volume("custom", [p[6] for p in placed], dims, package_weight_g=tare))
        left = rest
    return volumes


# ---------------------------------------------------------------- composições


def _best_single(units: list[Unit], packages: list, budget: _Budget) -> list[Volume]:
    """Embalagens em que tudo cabe, sem as que perdem para outra em peso, custo e em todas as medidas."""
    options = [_package_volume(units, p) for p in packages if fits(units, p, budget)]

    def worse(a: Volume, b: Volume) -> bool:
        pairs = list(zip(sorted(b.dims_mm), sorted(a.dims_mm)))
        pairs += [(b.gross_weight_g, a.gross_weight_g), (b.cost_cents, a.cost_cents)]
        return all(x <= y for x, y in pairs) and any(x < y for x, y in pairs)

    kept = [a for a in options if not any(worse(a, b) for b in options)]
    return sorted(kept, key=lambda v: Plan([v]).score)


def _split(units: list[Unit], first, packages: list, budget: _Budget) -> list[Volume]:
    """Vários volumes: enche a embalagem `first` até o resto caber em uma só."""
    volumes: list[Volume] = []
    left = units
    while left and len(volumes) < MAX_VOLUMES:
        single = _best_single(left, packages, budget)
        if single:
            return volumes + [single[0]]
        room, max_g = _limits(left, first)
        best: list[tuple] = []
        rest: list[Unit] = left
        if min(room) > 0:
            for order, prefer in _attempts(left):
                placed, over = _place(order, room, max_g, budget, prefer=prefer)
                if sum(p[6].volume for p in placed) > sum(p[6].volume for p in best):
                    best, rest = placed, over
        if best:
            volumes.append(_package_volume([p[6] for p in best], first))
            left = rest
            continue
        # O maior produto não entra nesta embalagem: resolve só ele e segue.
        unit = _orders(left)[0][0]
        alone = _best_single([unit], packages, budget)
        volumes += [alone[0]] if alone else _custom_volumes([unit], budget)
        left = list(left)
        left.remove(unit)  # só uma: unidades iguais são o mesmo objeto
    return volumes + (_custom_volumes(left, budget) if left else [])


def _group(units: list[Unit], packages: list, budget: _Budget) -> list[list[Volume]]:
    """Alternativas de volumes para um conjunto de produtos que pode viajar junto."""
    if not units:
        return [[]]
    if not packages:
        return [_custom_volumes(units, budget)]
    single = _best_single(units, packages, budget)
    if single:
        return [[v] for v in single]
    return [_split(units, p, packages, budget) for p in packages]


def _blocks(unit: Unit, quantity: int, packages: list) -> list[Unit]:
    """Muitas unidades iguais viram blocos encostados (3 × 2 × 2, por exemplo), que ainda caibam em alguma embalagem."""
    if quantity <= BLOCK_ABOVE or not unit.can_stack or unit.alone or unit.own_package:
        return [unit] * quantity
    rooms = [_room(p, _protected([unit], p)) for p in packages] or [(CUSTOM_MAX_SIDE_MM,) * 3]
    for size in range(math.ceil(quantity / BLOCK_ABOVE), 1, -1):
        shapes = [(a, b, size // a // b) for a in range(1, size + 1) if size % a == 0
                  for b in range(1, size // a + 1) if size // a % b == 0]
        dims = [tuple(unit.dims[i] * s[i] for i in range(3)) for s in shapes]
        for block in sorted(dims, key=lambda d: (max(d), sum(d), d)):
            one = replace(unit, dims=block, count=size, weight_g=unit.weight_g * size)
            fits_some = any(all(r[i] <= room[i] for i in range(3)) for room in rooms for r in one.rotations())
            if fits_some and (not packages or any(one.weight_g <= p.max_weight_g for p in packages)):
                return [one] * (quantity // size) + [unit] * (quantity % size)
    return [unit] * quantity


def compositions(items: list[tuple], packages: list | None = None, limit: int | None = None) -> list[Plan]:
    """items: (sku, quantidade, ...). Composições possíveis, da melhor para a pior estimativa. Sempre há ao menos uma."""
    packages = active_packages() if packages is None else packages
    merged: dict[int, list] = {}
    for sku, quantity, *_ in items:
        merged.setdefault(sku.pk, [sku, 0])[1] += int(quantity)
    budget = _Budget()
    fixed: list[Volume] = []
    together: list[Unit] = []
    missing = {}
    for sku, quantity in merged.values():
        unit = unit_from_sku(sku)
        if unit.missing:
            missing[unit.code] = list(unit.missing)
        if unit.alone:
            one = ([_own_volume(unit)] if unit.own_package
                   else _best_single([unit], packages, budget)[:1] or _custom_volumes([unit], budget))
            fixed += [replace(v) for _ in range(quantity) for v in one]
        else:
            together += _blocks(unit, quantity, packages)
    options = _group(together, packages, budget)
    own = [u for u in together if u.own_package]
    if own:  # o que pode ir na embalagem original também é testado fora da caixa
        rest = [u for u in together if not u.own_package]
        options += [[_own_volume(u) for u in own] + g for g in _group(rest, packages, budget)]
    plans = sorted((Plan(fixed + volumes, missing) for volumes in options), key=lambda p: p.score)
    unique, seen = [], set()
    for plan in plans:
        key = tuple(sorted((v.dims_mm, v.gross_weight_g, v.cost_cents) for v in plan.volumes))
        if key not in seen:
            seen.add(key)
            unique.append(plan)
    return unique[:limit] if limit else unique
