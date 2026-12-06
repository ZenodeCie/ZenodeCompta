from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("treasury", "0002_default_data"),
    ]

    operations = [
        migrations.CreateModel(
            name="Organization",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "name",
                    models.CharField(blank=True, max_length=200, verbose_name="nom de l'association"),
                ),
                (
                    "is_configured",
                    models.BooleanField(default=False, verbose_name="configurée"),
                ),
                (
                    "configured_at",
                    models.DateTimeField(blank=True, null=True, verbose_name="configurée le"),
                ),
            ],
            options={
                "verbose_name": "organisation",
            },
        ),
    ]
