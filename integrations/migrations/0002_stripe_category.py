from django.db import migrations


class Migration(migrations.Migration):
    """Historique : anciennement seed Stripe/catégorie. Plus aucune donnée créée."""

    dependencies = [
        ("treasury", "0002_default_data"),
        ("integrations", "0001_initial"),
    ]

    operations = []
