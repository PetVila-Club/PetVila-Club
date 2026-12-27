"""Identificação de produtos e planos nos eventos e no catálogo. Os dois usam estas funções: assim batem sempre."""

from __future__ import annotations


def sku_content_id(sku_pk: int) -> str:
    """ID do item no catálogo e em content_ids. Usa a chave do banco, que não muda se o código do SKU for editado."""
    return f"pv-{sku_pk}"


def plan_content_id(code: str) -> str:
    return f"club-{code}"


def _money(cents: int) -> float:
    return round(cents / 100, 2)


def sku_data(sku, *, price_cents: int, quantity: int = 1) -> dict:
    cid = sku_content_id(sku.pk)
    return {"business_vertical": "store", "content_type": "product", "content_ids": [cid],
            "contents": [{"id": cid, "quantity": quantity, "item_price": _money(price_cents)}],
            "content_name": sku.display_name, "product_id": sku.product_id, "sku": sku.code}


def order_data(order) -> dict:
    lines = [line for line in order.lines.all() if line.sku_id]
    return {"business_vertical": "store", "purchase_type": "one_time", "order_id": order.number,
            "content_type": "product", "content_ids": [sku_content_id(line.sku_id) for line in lines],
            "contents": [{"id": sku_content_id(line.sku_id), "quantity": line.quantity,
                          "item_price": _money(line.unit_price_cents)} for line in lines],
            "num_items": sum(line.quantity for line in lines), "sku": ",".join(line.sku_code for line in lines)[:200],
            "product_id": ",".join(str(line.sku.product_id) for line in lines)[:200]}


def period_label(months: int | None) -> str:
    return {1: "mensal", 3: "trimestral", 6: "semestral", 12: "anual"}.get(months or 1, f"{months} meses")


def plan_data(plan, months: int | None = None) -> dict:
    cid = plan_content_id(plan.code)
    data = {"business_vertical": "club", "content_type": "product", "content_ids": [cid],
            "contents": [{"id": cid, "quantity": 1}], "content_name": plan.name, "plan_id": plan.code,
            "plan_name": plan.name}
    if months:
        data["subscription_period"] = period_label(months)
    return data


def subscription_data(sub, purchase_type: str) -> dict:
    if sub.kind == sub.Kind.KIT:
        data = plan_data(sub.plan, sub.commitment_months or 1)
    else:
        data = sku_data(sub.sku, price_cents=round(sub.price_cents / max(1, sub.quantity)), quantity=sub.quantity)
        data["subscription_period"] = f"a cada {sub.frequency_days} dias"
    return {**data, "purchase_type": purchase_type}
