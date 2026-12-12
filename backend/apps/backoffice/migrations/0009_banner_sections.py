from django.db import migrations, models


class Migration(migrations.Migration):
    """Banners da store: cada banner passa a ter uma seção (os que existem ficam na Home)."""

    dependencies = [
        ("backoffice", "0008_banner_visual"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="homebanner",
            options={"ordering": ["position", "id"], "verbose_name": "banner da store",
                     "verbose_name_plural": "banners da store"},
        ),
        migrations.AddField(
            model_name="homebanner",
            name="section",
            field=models.CharField(
                choices=[("home", "Home"), ("loja", "Loja e departamentos"), ("club", "Club (boxes)"),
                         ("produto", "Página de produto"), ("carrinho", "Carrinho"), ("ajuda", "Ajuda"),
                         ("minha_vila", "Minha Vila")],
                db_index=True, default="home", max_length=20, verbose_name="seção da loja"),
        ),
        migrations.AddField(
            model_name="homebanner",
            name="department",
            field=models.SlugField(
                blank=True, max_length=50, verbose_name="departamento",
                help_text="Só na seção Loja: vazio = a loja toda; com o departamento, só nele (e nas subcategorias dele)."),
        ),
    ]
