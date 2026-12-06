import calendar
import os
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.db.models import Sum
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone

ZERO = Decimal("0.00")
MAX_RECEIPT_SIZE = 10 * 1024 * 1024
RECEIPT_EXTENSIONS = ["pdf", "jpg", "jpeg", "png", "webp"]
LOCKED_MESSAGE = "L'exercice correspondant à cette date est clôturé."


def total(queryset):
    value = queryset.aggregate(total=Sum("amount"))["total"] or ZERO
    return Decimal(str(value)).quantize(Decimal("0.01"))


class Organization(models.Model):
    """Singleton — état de configuration initiale de l'instance."""

    name = models.CharField("nom de l'association", max_length=200, blank=True)
    is_configured = models.BooleanField("configurée", default=False)
    configured_at = models.DateTimeField("configurée le", null=True, blank=True)

    class Meta:
        verbose_name = "paramètres"
        verbose_name_plural = "Paramètres"

    def __str__(self):
        return self.name or "Non configurée"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    def configured(cls):
        try:
            return cls.objects.filter(pk=1, is_configured=True).exists()
        except Exception:
            # Table absente pendant migrate / reset
            return True


def validate_receipt_size(file):
    if file.size > MAX_RECEIPT_SIZE:
        raise ValidationError("Le fichier dépasse la taille maximale de 10 Mo.")


RECEIPT_VALIDATORS = [FileExtensionValidator(RECEIPT_EXTENSIONS), validate_receipt_size]


class Kind(models.TextChoices):
    INCOME = "income", "Recette"
    EXPENSE = "expense", "Dépense"


class PaymentMethod(models.TextChoices):
    TRANSFER = "transfer", "Virement"
    CARD = "card", "Carte bancaire"
    CHECK = "check", "Chèque"
    CASH = "cash", "Espèces"
    DIRECT_DEBIT = "direct_debit", "Prélèvement"
    OTHER = "other", "Autre"


class FiscalYear(models.Model):
    label = models.CharField("libellé", max_length=50)
    start_date = models.DateField("début")
    end_date = models.DateField("fin")
    is_closed = models.BooleanField("clôturé", default=False)

    class Meta:
        ordering = ["-start_date"]
        verbose_name = "exercice"

    def __str__(self):
        return self.label

    def clean(self):
        if not (self.start_date and self.end_date):
            return
        if self.end_date <= self.start_date:
            raise ValidationError("La date de fin doit être postérieure à la date de début.")
        overlapping = FiscalYear.objects.filter(
            start_date__lte=self.end_date, end_date__gte=self.start_date
        ).exclude(pk=self.pk)
        if overlapping.exists():
            raise ValidationError("Cet exercice chevauche un exercice existant.")

    def contains(self, day):
        return self.start_date <= day <= self.end_date

    @classmethod
    def for_date(cls, day):
        return cls.objects.filter(start_date__lte=day, end_date__gte=day).first()

    @classmethod
    def current(cls):
        return cls.for_date(timezone.localdate()) or cls.objects.first()

    @classmethod
    def is_locked(cls, day):
        return cls.objects.filter(start_date__lte=day, end_date__gte=day, is_closed=True).exists()


def mark_locked(entries):
    """Set `locked` on each entry without querying the fiscal years once per row."""
    periods = list(FiscalYear.objects.filter(is_closed=True).values_list("start_date", "end_date"))
    for entry in entries:
        entry.locked = any(start <= entry.date <= end for start, end in periods)
    return entries


class Account(models.Model):
    class Type(models.TextChoices):
        BANK = "bank", "Compte bancaire"
        CASH = "cash", "Caisse"

    name = models.CharField("nom", max_length=100, unique=True)
    type = models.CharField("type", max_length=10, choices=Type, default=Type.BANK)
    iban = models.CharField("IBAN", max_length=34, blank=True)
    opening_balance = models.DecimalField(
        "solde initial", max_digits=12, decimal_places=2, default=ZERO
    )
    opening_date = models.DateField("date d'ouverture")
    is_active = models.BooleanField("actif", default=True)

    class Meta:
        ordering = ["-is_active", "name"]
        verbose_name = "compte"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("account_detail", args=[self.pk])

    def balance(self, until=None):
        transactions = self.transactions.all()
        incoming = self.transfers_in.all()
        outgoing = self.transfers_out.all()
        if until is not None:
            transactions = transactions.filter(date__lte=until)
            incoming = incoming.filter(date__lte=until)
            outgoing = outgoing.filter(date__lte=until)
        return (
            self.opening_balance
            + total(transactions.filter(kind=Kind.INCOME))
            - total(transactions.filter(kind=Kind.EXPENSE))
            + total(incoming)
            - total(outgoing)
        )


class Category(models.Model):
    name = models.CharField("nom", max_length=100)
    kind = models.CharField("sens", max_length=10, choices=Kind)
    is_active = models.BooleanField("active", default=True)

    class Meta:
        ordering = ["kind", "name"]
        verbose_name = "catégorie"
        constraints = [
            models.UniqueConstraint(fields=["name", "kind"], name="unique_category_per_kind")
        ]

    def __str__(self):
        return self.name


def add_months(day: date, months: int) -> date:
    """Add calendar months, clamping the day to the last day of the target month."""
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


class Recurrence(models.TextChoices):
    WEEKLY = "weekly", "Chaque semaine"
    MONTHLY = "monthly", "Chaque mois"
    QUARTERLY = "quarterly", "Chaque trimestre"
    YEARLY = "yearly", "Chaque année"


class RecurringPayment(models.Model):
    label = models.CharField("libellé", max_length=200)
    kind = models.CharField("sens", max_length=10, choices=Kind, default=Kind.EXPENSE)
    account = models.ForeignKey(
        Account, models.PROTECT, related_name="recurring_payments", verbose_name="compte"
    )
    category = models.ForeignKey(
        Category, models.PROTECT, related_name="recurring_payments", verbose_name="catégorie"
    )
    amount = models.DecimalField(
        "montant", max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    payee = models.CharField("tiers", max_length=200, blank=True)
    payment_method = models.CharField(
        "moyen de paiement", max_length=20, choices=PaymentMethod, default=PaymentMethod.TRANSFER
    )
    frequency = models.CharField(
        "fréquence", max_length=20, choices=Recurrence, default=Recurrence.MONTHLY
    )
    start_date = models.DateField("première échéance")
    next_date = models.DateField("prochaine échéance")
    end_date = models.DateField("fin (optionnel)", null=True, blank=True)
    is_active = models.BooleanField("actif", default=True)
    notes = models.TextField("notes", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["is_active", "next_date", "label"]
        verbose_name = "paiement régulier"
        verbose_name_plural = "paiements réguliers"

    def __str__(self):
        return self.label

    def get_absolute_url(self):
        return reverse("recurring_update", args=[self.pk])

    def clean(self):
        errors = {}
        if self.category_id and self.kind and self.category.kind != self.kind:
            errors["category"] = "Cette catégorie ne correspond pas au sens du paiement."
        if self.end_date and self.start_date and self.end_date < self.start_date:
            errors["end_date"] = "La date de fin doit être postérieure au début."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.next_date:
            self.next_date = self.start_date
        super().save(*args, **kwargs)

    def advance_date(self, from_date=None):
        day = from_date or self.next_date or self.start_date
        if self.frequency == Recurrence.WEEKLY:
            return day + timedelta(days=7)
        if self.frequency == Recurrence.MONTHLY:
            return add_months(day, 1)
        if self.frequency == Recurrence.QUARTERLY:
            return add_months(day, 3)
        if self.frequency == Recurrence.YEARLY:
            return add_months(day, 12)
        return add_months(day, 1)

    @property
    def is_due(self):
        if not self.is_active:
            return False
        today = timezone.localdate()
        if self.next_date > today:
            return False
        if self.end_date and self.next_date > self.end_date:
            return False
        return True


class Transaction(models.Model):
    date = models.DateField("date")
    account = models.ForeignKey(
        Account, models.PROTECT, related_name="transactions", verbose_name="compte"
    )
    kind = models.CharField("sens", max_length=10, choices=Kind, default=Kind.EXPENSE)
    amount = models.DecimalField(
        "montant", max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    category = models.ForeignKey(
        Category, models.PROTECT, related_name="transactions", verbose_name="catégorie"
    )
    label = models.CharField("libellé", max_length=200)
    payee = models.CharField("tiers", max_length=200, blank=True)
    payment_method = models.CharField(
        "moyen de paiement", max_length=20, choices=PaymentMethod, default=PaymentMethod.TRANSFER
    )
    reference = models.CharField("n° de pièce", max_length=50, blank=True)
    reconciled = models.BooleanField("pointée", default=False)
    notes = models.TextField("notes", blank=True)
    recurring_payment = models.ForeignKey(
        "RecurringPayment",
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="transactions",
        verbose_name="paiement régulier",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "opération"

    def __str__(self):
        return f"{self.date:%d/%m/%Y} {self.label}"

    def get_absolute_url(self):
        return reverse("transaction_detail", args=[self.pk])

    def clean(self):
        errors = {}
        if self.category_id and self.kind and self.category.kind != self.kind:
            errors["category"] = "Cette catégorie ne correspond pas au sens de l'opération."
        if self.date:
            if self.account_id and self.date < self.account.opening_date:
                errors["date"] = "La date est antérieure à l'ouverture du compte."
            elif FiscalYear.is_locked(self.date):
                errors["date"] = LOCKED_MESSAGE
        if errors:
            raise ValidationError(errors)

    @property
    def is_locked(self):
        return FiscalYear.is_locked(self.date)

    @property
    def is_income(self):
        return self.kind == Kind.INCOME


class Transfer(models.Model):
    date = models.DateField("date")
    from_account = models.ForeignKey(
        Account, models.PROTECT, related_name="transfers_out", verbose_name="compte débité"
    )
    to_account = models.ForeignKey(
        Account, models.PROTECT, related_name="transfers_in", verbose_name="compte crédité"
    )
    amount = models.DecimalField(
        "montant", max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    label = models.CharField("libellé", max_length=200, blank=True)
    reference = models.CharField("n° de pièce", max_length=50, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "virement interne"
        verbose_name_plural = "virements internes"

    def __str__(self):
        return f"{self.from_account} → {self.to_account}"

    def clean(self):
        if self.from_account_id and self.from_account_id == self.to_account_id:
            raise ValidationError("Les comptes débité et crédité doivent être différents.")
        if not self.date:
            return
        for field in ("from_account", "to_account"):
            if not getattr(self, f"{field}_id"):
                continue
            account = getattr(self, field)
            if self.date < account.opening_date:
                raise ValidationError(
                    {"date": f"La date est antérieure à l'ouverture de {account}."}
                )
        if FiscalYear.is_locked(self.date):
            raise ValidationError({"date": LOCKED_MESSAGE})

    @property
    def is_locked(self):
        return FiscalYear.is_locked(self.date)


class Receipt(models.Model):
    file = models.FileField("fichier", upload_to="receipts/%Y/", validators=RECEIPT_VALIDATORS)
    original_name = models.CharField("nom du fichier", max_length=255, blank=True)
    transaction = models.ForeignKey(
        Transaction,
        models.CASCADE,
        null=True,
        blank=True,
        related_name="receipts",
        verbose_name="opération",
    )
    uploaded_at = models.DateTimeField("ajouté le", auto_now_add=True)

    class Meta:
        ordering = ["uploaded_at"]
        verbose_name = "justificatif"

    def __str__(self):
        return self.original_name or os.path.basename(self.file.name)

    def save(self, *args, **kwargs):
        if not self.original_name and self.file:
            self.original_name = os.path.basename(self.file.name)[:255]
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("receipt_download", args=[self.pk])


@receiver(post_delete, sender=Receipt)
def delete_receipt_file(sender, instance, **kwargs):
    instance.file.delete(save=False)
