from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum
from django.urls import reverse

from treasury.models import ZERO, Category, Kind, Receipt, Transaction, total


class ExpenseClaim(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Brouillon"
        SUBMITTED = "submitted", "Soumise"
        APPROVED = "approved", "Validée"
        PARTIALLY_PAID = "partially_paid", "Partiellement remboursée"
        PAID = "paid", "Remboursée"
        REJECTED = "rejected", "Refusée"
        WAIVED = "waived", "Abandon de frais"

    title = models.CharField("objet", max_length=200)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        models.PROTECT,
        null=True,
        blank=True,
        related_name="expense_claims",
        verbose_name="demandeur",
    )
    requester_name = models.CharField(
        "nom du demandeur",
        max_length=150,
        blank=True,
        help_text="Pour un bénévole qui n'a pas de compte utilisateur.",
    )
    status = models.CharField("statut", max_length=20, choices=Status, default=Status.DRAFT)
    notes = models.TextField("remarques", blank=True)
    created_at = models.DateTimeField("créée le", auto_now_add=True)
    submitted_at = models.DateTimeField("soumise le", null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="traitée par",
    )
    reviewed_at = models.DateTimeField("traitée le", null=True, blank=True)
    review_comment = models.CharField("commentaire", max_length=255, blank=True)
    settled_on = models.DateField("date de règlement", null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "note de frais"
        verbose_name_plural = "notes de frais"

    def __str__(self):
        return f"{self.number} {self.title}"

    def get_absolute_url(self):
        return reverse("claims:detail", args=[self.pk])

    def clean(self):
        if not self.requester_id and not self.requester_name:
            raise ValidationError("Indiquez un demandeur ou un nom de demandeur.")

    @property
    def number(self):
        return f"NDF-{self.pk:04d}"

    @property
    def requester_display(self):
        if self.requester_id:
            return self.requester.get_full_name() or self.requester.get_username()
        return self.requester_name

    @property
    def total(self):
        return total(self.lines.all())

    @property
    def amount_paid(self):
        value = self.payments.aggregate(total=Sum("amount"))["total"] or ZERO
        return Decimal(str(value)).quantize(Decimal("0.01"))

    @property
    def amount_remaining(self):
        remaining = (self.total - self.amount_paid).quantize(Decimal("0.01"))
        return remaining if remaining > ZERO else ZERO

    @property
    def is_editable(self):
        return self.status == self.Status.DRAFT

    @property
    def can_receive_payment(self):
        return self.status in {self.Status.APPROVED, self.Status.PARTIALLY_PAID}


class ClaimLine(models.Model):
    claim = models.ForeignKey(
        ExpenseClaim, models.CASCADE, related_name="lines", verbose_name="note de frais"
    )
    date = models.DateField("date")
    description = models.CharField("description", max_length=200)
    category = models.ForeignKey(
        Category,
        models.PROTECT,
        limit_choices_to={"kind": Kind.EXPENSE},
        related_name="claim_lines",
        verbose_name="catégorie",
    )
    amount = models.DecimalField(
        "montant", max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    receipt = models.OneToOneField(
        Receipt,
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="claim_line",
        verbose_name="justificatif",
    )
    transaction = models.ForeignKey(
        Transaction,
        models.PROTECT,
        null=True,
        blank=True,
        related_name="claim_lines",
        verbose_name="opération de remboursement",
    )

    class Meta:
        ordering = ["date", "id"]
        verbose_name = "dépense"

    def __str__(self):
        return self.description


class ClaimPayment(models.Model):
    """Un versement (éventuellement partiel) sur une note de frais."""

    claim = models.ForeignKey(
        ExpenseClaim, models.CASCADE, related_name="payments", verbose_name="note de frais"
    )
    transaction = models.OneToOneField(
        Transaction,
        models.PROTECT,
        related_name="claim_payment",
        verbose_name="opération",
    )
    amount = models.DecimalField(
        "montant", max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    date = models.DateField("date")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "id"]
        verbose_name = "remboursement"
        verbose_name_plural = "remboursements"

    def __str__(self):
        return f"{self.claim.number} · {self.amount}"
