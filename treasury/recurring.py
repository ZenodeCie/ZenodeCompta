from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .models import FiscalYear, Receipt, RecurringPayment, Transaction


def _receipt_body(payment: RecurringPayment, day) -> str:
    return "\n".join(
        [
            "Justificatif — paiement régulier",
            "",
            f"Libellé     : {payment.label}",
            f"Échéance    : {day.strftime('%d/%m/%Y')}",
            f"Fréquence   : {payment.get_frequency_display()}",
            f"Montant     : {payment.amount} EUR",
            f"Sens        : {payment.get_kind_display()}",
            f"Compte      : {payment.account}",
            f"Catégorie   : {payment.category}",
            f"Tiers       : {payment.payee or '—'}",
            "",
            "Écriture générée automatiquement depuis un paiement régulier.",
            "Vous pouvez remplacer cette pièce par le justificatif définitif.",
            "",
        ]
    )


@transaction.atomic
def generate_occurrence(payment: RecurringPayment, until=None) -> list[Transaction]:
    """Génère les écritures dues jusqu'à `until` (défaut : aujourd'hui)."""
    until = until or timezone.localdate()
    created = []
    # Reload for lock / fresh next_date
    payment = RecurringPayment.objects.select_for_update().get(pk=payment.pk)
    if not payment.is_active:
        return created

    while payment.next_date <= until:
        if payment.end_date and payment.next_date > payment.end_date:
            payment.is_active = False
            payment.save(update_fields=["is_active"])
            break
        if FiscalYear.is_locked(payment.next_date):
            # Skip locked periods but still advance to avoid stuck loop
            payment.next_date = payment.advance_date()
            payment.save(update_fields=["next_date"])
            continue

        day = payment.next_date
        entry = Transaction(
            date=day,
            account=payment.account,
            kind=payment.kind,
            amount=payment.amount,
            category=payment.category,
            label=payment.label,
            payee=payment.payee,
            payment_method=payment.payment_method,
            notes=payment.notes or f"Paiement régulier #{payment.pk}",
            recurring_payment=payment,
            reconciled=False,
        )
        entry.full_clean()
        entry.save()
        filename = f"recurring-{payment.pk}-{day.isoformat()}.txt"
        Receipt.objects.create(
            transaction=entry,
            file=ContentFile(_receipt_body(payment, day).encode("utf-8"), name=filename),
            original_name=filename,
        )
        created.append(entry)

        payment.next_date = payment.advance_date(day)
        if payment.end_date and payment.next_date > payment.end_date:
            payment.is_active = False
            payment.save(update_fields=["next_date", "is_active"])
            break
        payment.save(update_fields=["next_date"])

    return created


def generate_all_due(until=None) -> list[Transaction]:
    until = until or timezone.localdate()
    created = []
    due = RecurringPayment.objects.filter(is_active=True, next_date__lte=until).select_related(
        "account", "category"
    )
    for payment in due:
        created.extend(generate_occurrence(payment, until=until))
    return created
