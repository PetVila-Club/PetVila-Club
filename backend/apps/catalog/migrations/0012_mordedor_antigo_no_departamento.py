"""Categoria única (14/12/2026): a categoria antiga "mordedor" ficou como um segundo "Mordedores" no menu.

Os produtos dela vão para o departamento Mordedores (a mesma situação de box de antes: fora dos boxes) e ela fica
arquivada. Nada é apagado.
"""

from django.db import migrations


def forwards(apps, schema_editor):
    Category = apps.get_model("catalog", "Category")
    Product = apps.get_model("catalog", "Product")
    Item = apps.get_model("purchasing", "PurchaseInvoiceItem")
    old = Category.objects.filter(slug="mordedor", parent__isnull=True).first()
    dept = Category.objects.filter(slug="mordedores", parent__isnull=True, is_archived=False).first()
    if old is None or dept is None or old.pk == dept.pk:
        return
    Product.objects.filter(category=old).update(category=dept)
    Item.objects.filter(category=old).update(category=dept)
    old.is_archived, old.show_in_store, old.is_kit_category = True, False, False
    old.save(update_fields=["is_archived", "show_in_store", "is_kit_category"])


class Migration(migrations.Migration):
    dependencies = [("catalog", "0011_categoria_unica"), ("purchasing", "0003_box_tambem_na_loja")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
