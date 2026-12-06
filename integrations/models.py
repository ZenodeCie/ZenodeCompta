from django.db import models
from django.urls import reverse

from treasury.models import Account, Category, Kind, Transaction

from .crypto import decrypt, encrypt


class Provider(models.TextChoices):
    STRIPE = "stripe", "Stripe"


class StripeImportMode(models.TextChoices):
    PAYOUTS = "payouts", "Virements vers la banque uniquement (payouts, montant net)"
    INVOICES = "invoices", "Factures payées uniquement (montant brut)"
    BOTH = "both", "Virements et factures"


class Integration(models.Model):
    provider = models.CharField("fournisseur", max_length=30, choices=Provider, unique=True)
    is_enabled = models.BooleanField("activée", default=False)
    api_key_encrypted = models.TextField("clé API", blank=True)
    webhook_secret_encrypted = models.TextField("secret webhook", blank=True)
    account = models.ForeignKey(
        Account,
        models.PROTECT,
        null=True,
        blank=True,
        related_name="integrations",
        verbose_name="compte crédité",
        limit_choices_to={"is_active": True},
    )
    category = models.ForeignKey(
        Category,
        models.PROTECT,
        null=True,
        blank=True,
        related_name="integrations",
        verbose_name="catégorie",
        limit_choices_to={"kind": Kind.INCOME, "is_active": True},
    )
    import_mode = models.CharField(
        "à importer",
        max_length=20,
        choices=StripeImportMode,
        default=StripeImportMode.PAYOUTS,
        help_text="Recommandé : virements (payouts) pour ne comptabiliser que le net reçu en banque.",
    )
    label_prefix = models.CharField(
        "préfixe de libellé",
        max_length=80,
        blank=True,
        default="Stripe",
        help_text="Ajouté devant le libellé des écritures importées.",
    )
    last_synced_at = models.DateTimeField("dernière sync", null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["provider"]
        verbose_name = "intégration"

    def __str__(self):
        return self.get_provider_display()

    def get_absolute_url(self):
        if self.provider == Provider.STRIPE:
            return reverse("integrations:stripe")
        return reverse("integrations:list")

    @property
    def api_key(self):
        return decrypt(self.api_key_encrypted)

    @api_key.setter
    def api_key(self, value):
        self.api_key_encrypted = encrypt(value.strip()) if value else ""

    @property
    def webhook_secret(self):
        return decrypt(self.webhook_secret_encrypted)

    @webhook_secret.setter
    def webhook_secret(self, value):
        self.webhook_secret_encrypted = encrypt(value.strip()) if value else ""

    @property
    def is_ready(self):
        return bool(self.is_enabled and self.api_key and self.account_id and self.category_id)

    @property
    def api_key_hint(self):
        key = self.api_key
        if not key:
            return ""
        if len(key) < 10:
            return "••••"
        return f"{key[:7]}…{key[-4:]}"

    @property
    def imports_payouts(self):
        return self.import_mode in {
            StripeImportMode.PAYOUTS,
            StripeImportMode.BOTH,
        }

    @property
    def imports_invoices(self):
        return self.import_mode in {
            StripeImportMode.INVOICES,
            StripeImportMode.BOTH,
        }

    @property
    def webhook_events(self):
        events = []
        if self.imports_payouts:
            events.append("payout.paid")
        if self.imports_invoices:
            events.append("invoice.paid")
        return events


class ImportedEvent(models.Model):
    integration = models.ForeignKey(
        Integration, models.CASCADE, related_name="events", verbose_name="intégration"
    )
    external_id = models.CharField("id externe", max_length=120)
    event_type = models.CharField("type", max_length=80, blank=True)
    description = models.CharField("description", max_length=255, blank=True)
    amount = models.DecimalField("montant", max_digits=12, decimal_places=2, null=True, blank=True)
    transaction = models.ForeignKey(
        Transaction,
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="imported_events",
        verbose_name="opération",
    )
    raw = models.JSONField("données", default=dict, blank=True)
    created_at = models.DateTimeField("importé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "événement importé"
        constraints = [
            models.UniqueConstraint(
                fields=["integration", "external_id"], name="unique_imported_event"
            )
        ]

    def __str__(self):
        return self.external_id
