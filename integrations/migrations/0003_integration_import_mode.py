from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("integrations", "0002_stripe_category"),
    ]

    operations = [
        migrations.AddField(
            model_name="integration",
            name="import_mode",
            field=models.CharField(
                choices=[
                    ("payouts", "Virements vers la banque uniquement (payouts, montant net)"),
                    ("invoices", "Factures payées uniquement (montant brut)"),
                    ("both", "Virements et factures"),
                ],
                default="payouts",
                help_text="Recommandé : virements (payouts) pour ne comptabiliser que le net reçu en banque.",
                max_length=20,
                verbose_name="à importer",
            ),
        ),
    ]
