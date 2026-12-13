"""Produto do box também é vendido na loja (Felipe, 13/12/2026): "só box" passa a "loja e boxes".

Vale para os SKUs e para os itens de nota de compra. Nada é publicado: o produto continua precisando de preço,
estoque e estar ativo para aparecer na loja.
"""

from django.db import migrations


def forwards(apps, schema_editor):
    SKU = apps.get_model("catalog", "SKU")
    Item = apps.get_model("purchasing", "PurchaseInvoiceItem")
    SKU.objects.filter(purpose="box").update(purpose="store_box", sellable_in_store=True)
    Item.objects.filter(destination="box").update(destination="store_box")


class Migration(migrations.Migration):
    dependencies = [
        ("purchasing", "0002_importacao_por_pdf"),
        ("catalog", "0010_compras_nfe_dados"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
