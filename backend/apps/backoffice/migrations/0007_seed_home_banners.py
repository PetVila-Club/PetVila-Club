"""Cria os três banners que estavam fixos no código da home (Loja, Club e Mordedores), agora editáveis no /admin."""

from django.db import migrations
from django.db.models import Q

BANNERS = [
    dict(name="Loja", position=0, theme="patinha", visual="boxes", title="Tudo o que o seu cão", emphasis="ama.",
         intro="Escolhido com cuidado.",
         description="Brinquedos, snacks, higiene e alimentação, com o mesmo olhar da curadoria PetVila.",
         cta_label="Explorar a loja", cta_url="/loja", secondary_label="Conheça o Club", secondary_url="/planos"),
    dict(name="Club", position=1, theme="terra", visual="boxes", title="Um box por mês.", emphasis="Do jeito dele.",
         intro="Conheça o Club PetVila.",
         description="Escolha seu box e cadastre o perfil do seu cão. A curadoria cuida da seleção, e você acompanha "
                     "tudo na Minha Vila.",
         cta_label="Conhecer os boxes", cta_url="/planos"),
    dict(name="Mordedores", position=2, theme="chamego", visual="photo_round", title="Para quem gosta de",
         emphasis="roer.", intro="Mordedores na PetVila.",
         description="Confira os modelos, tamanhos e materiais disponíveis e escolha o próximo mordedor do seu cão.",
         cta_label="Ver mordedores", cta_url="/loja?section=mordedores"),
]


def seed(apps, schema_editor):
    HomeBanner = apps.get_model("backoffice", "HomeBanner")
    Product = apps.get_model("catalog", "Product")
    if HomeBanner.objects.exists():
        return
    chew = (Product.objects.filter(is_active=True)
            .filter(Q(store_category__slug="mordedores") | Q(store_category__parent__slug="mordedores"))
            .filter(Q(images__isnull=False) | ~Q(image="")).order_by("name").first())
    for data in BANNERS:
        banner = HomeBanner(**data)
        if data["visual"] != "boxes":
            banner.product = chew
            banner.is_active = chew is not None  # sem foto, fica desligado até alguém escolher uma no painel
        banner.save()


class Migration(migrations.Migration):
    dependencies = [
        ("backoffice", "0006_home_banners"),
        ("catalog", "0007_sku_icms_origin"),
    ]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
