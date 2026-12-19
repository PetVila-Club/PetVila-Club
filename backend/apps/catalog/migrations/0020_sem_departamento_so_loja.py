"""Tira do menu o departamento "Só loja (fora dos kits)" (pedido do Felipe, 19/12/2026).

O menu já tem o botão Store e os departamentos; "Só loja" não diz nada a quem compra. Cada produto dele vai para a
subcategoria do menu em que já estava marcado (categoria na loja antiga). Se sobrar algum sem lugar, o departamento
fica como está, para o Felipe escolher em Configurações › Categorias; vazio, é arquivado.
"""
from django.db import migrations


def forwards(apps, schema_editor):
    Category = apps.get_model("catalog", "Category")
    Product = apps.get_model("catalog", "Product")
    old = Category.objects.filter(slug="loja", is_archived=False).first()
    if old is None:
        return
    for p in Product.objects.filter(category=old).select_related("store_category"):
        slug = p.store_category.slug if p.store_category_id else None
        dst = Category.objects.filter(slug=slug, is_archived=False).exclude(pk=old.pk).first() if slug else None
        if dst is not None:
            Product.objects.filter(pk=p.pk).update(category=dst)
    if Product.objects.filter(category=old).exists() or Category.objects.filter(parent=old).exists():
        return
    old.is_archived, old.show_in_store = True, False
    old.save(update_fields=["is_archived", "show_in_store"])
    old.extra_products.clear()
    for plan in old.box_plans.all():
        plan.eligible_categories.remove(old)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0019_produto_categorias_extras")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
