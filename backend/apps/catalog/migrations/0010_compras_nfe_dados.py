"""Compras via NF-e (13/12/2026): categorias que faltavam (D6), prefixos de SKU (D8) e situação do NCM já cadastrado."""

from django.db import migrations

NEW_CATEGORIES = [
    # slug, nome, ordem, descrição, exibir na loja
    ("snack-convencional", "Snacks convencionais", 50, "Petiscos industrializados. Fora dos boxes, vendidos na loja.", True),
    ("racoes", "Rações", 60, "Rações secas e úmidas completas.", True),
    ("acessorios", "Acessórios", 70, "Coleiras, guias, comedouros, camas e afins.", True),
    ("insumos-operacionais", "Insumos operacionais", 90,
     "Caixas, papel de seda, fitas, etiquetas, embalagens e materiais de expedição. Nunca aparecem na loja.", False),
]

PREFIXES = {
    "brinquedos": "BRQ", "mordedor-resistente": "MDR", "mordedor-natural": "MDN", "higiene": "HIG",
    "complemento-alimentar": "CPA", "snack-natural": "SNN", "cuidado-bem-estar": "CBE", "snack-convencional": "SNC",
    "racoes": "RAC", "acessorios": "ACS", "insumos-operacionais": "INS", "originals": "ORI",
}


def forwards(apps, schema_editor):
    Category = apps.get_model("catalog", "Category")
    SKU = apps.get_model("catalog", "SKU")
    for slug, name, sort, description, show in NEW_CATEGORIES:
        Category.objects.get_or_create(slug=slug, defaults={"name": name, "sort": sort, "description": description,
                                                            "show_in_store": show, "is_kit_category": False})
    for slug, prefix in PREFIXES.items():
        Category.objects.filter(slug=slug, sku_prefix="").update(sku_prefix=prefix)
    SKU.objects.exclude(ncm="").update(ncm_status="supplier")


class Migration(migrations.Migration):
    dependencies = [("catalog", "0009_compras_nfe_campos")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
