from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_user_email_confirmation_pending")]

    operations = [
        migrations.AddField(
            model_name="user",
            name="password_pending",
            field=models.BooleanField(default=False, verbose_name="senha ainda não criada"),
        ),
    ]
