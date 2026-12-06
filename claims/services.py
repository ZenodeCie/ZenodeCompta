from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from treasury.models import ZERO, FiscalYear, Kind, LOCKED_MESSAGE, Receipt, Transaction

from .models import ClaimPayment, ExpenseClaim

Status = ExpenseClaim.Status


class ClaimError(Exception):
    pass


def _require_status(claim, *statuses):
    if claim.status not in statuses:
        raise ClaimError(f"Action impossible : la note est « {claim.get_status_display()} ».")


def _review(claim, user, status, comment=""):
    claim.status = status
    claim.reviewed_by = user
    claim.reviewed_at = timezone.now()
    claim.review_comment = comment


def submit(claim):
    _require_status(claim, Status.DRAFT)
    if not claim.lines.exists():
        raise ClaimError("La note ne contient aucune dépense.")
    claim.status = Status.SUBMITTED
    claim.submitted_at = timezone.now()
    claim.save()


def approve(claim, user):
    _require_status(claim, Status.SUBMITTED)
    _review(claim, user, Status.APPROVED)
    claim.save()


def reject(claim, user, comment=""):
    _require_status(claim, Status.SUBMITTED, Status.APPROVED)
    if claim.payments.exists():
        raise ClaimError("Impossible de refuser une note déjà partiellement remboursée.")
    _review(claim, user, Status.REJECTED, comment)
    claim.save()


def reopen(claim):
    _require_status(claim, Status.REJECTED)
    claim.status = Status.DRAFT
    claim.save()


def _payment_category(claim):
    """Catégorie de la plus grosse ligne encore non liée (sinon la première)."""
    lines = list(claim.lines.select_related("category").order_by("-amount", "id"))
    if not lines:
        raise ClaimError("La note ne contient aucune dépense.")
    unpaid = [line for line in lines if line.transaction_id is None]
    return (unpaid[0] if unpaid else lines[0]).category


def _attach_installment_receipt(entry: Transaction, claim: ExpenseClaim, amount: Decimal):
    body = "\n".join(
        [
            "Justificatif — remboursement de note de frais",
            "",
            f"Note        : {claim.number} — {claim.title}",
            f"Demandeur   : {claim.requester_display}",
            f"Montant     : {amount} EUR",
            f"Total note  : {claim.total} EUR",
            f"Déjà versé  : {claim.amount_paid} EUR",
            f"Reste       : {claim.amount_remaining} EUR",
            "",
        ]
    )
    filename = f"{claim.number.lower()}-remb-{entry.pk}.txt"
    Receipt.objects.create(
        transaction=entry,
        file=ContentFile(body.encode("utf-8"), name=filename),
        original_name=filename,
    )


def _link_lines_and_receipts_when_complete(claim: ExpenseClaim, entry: Transaction):
    """Quand la note est soldée, rattache les lignes et justificatifs à la dernière opération."""
    for line in claim.lines.select_related("receipt"):
        if line.transaction_id is None:
            line.transaction = entry
            line.save(update_fields=["transaction"])
        if line.receipt_id and line.receipt.transaction_id is None:
            line.receipt.transaction = entry
            line.receipt.save(update_fields=["transaction"])


@transaction.atomic
def pay(claim, account, day, payment_method, amount=None):
    """Enregistre un remboursement (total ou partiel) en trésorerie."""
    _require_status(claim, Status.APPROVED, Status.PARTIALLY_PAID)
    if FiscalYear.is_locked(day):
        raise ClaimError(LOCKED_MESSAGE)

    remaining = claim.amount_remaining
    if remaining <= ZERO:
        raise ClaimError("Cette note est déjà entièrement remboursée.")

    if amount is None:
        amount = remaining
    amount = Decimal(amount).quantize(Decimal("0.01"))
    if amount <= ZERO:
        raise ClaimError("Le montant du remboursement doit être positif.")
    if amount > remaining:
        raise ClaimError(
            f"Le montant ({amount} €) dépasse le reste à rembourser ({remaining} €)."
        )

    # Full payment of an untouched claim: keep previous behaviour (1 écriture / catégorie).
    if amount == claim.total and not claim.payments.exists():
        return _pay_full_by_category(claim, account, day, payment_method)

    category = _payment_category(claim)
    label = f"Remboursement {claim.number} – {claim.title}"
    if amount < remaining or claim.payments.exists():
        label = f"Remboursement partiel {claim.number} – {claim.title}"
    label = label[:200]

    entry = Transaction(
        date=day,
        account=account,
        kind=Kind.EXPENSE,
        category=category,
        amount=amount,
        label=label,
        payee=claim.requester_display,
        payment_method=payment_method,
        reference=claim.number,
    )
    try:
        entry.full_clean()
    except ValidationError as error:
        raise ClaimError(" ".join(error.messages)) from error
    entry.save()

    ClaimPayment.objects.create(claim=claim, transaction=entry, amount=amount, date=day)
    _attach_installment_receipt(entry, claim, amount)

    claim.refresh_from_db()
    if claim.amount_remaining <= ZERO:
        claim.status = Status.PAID
        claim.settled_on = day
        claim.save(update_fields=["status", "settled_on"])
        _link_lines_and_receipts_when_complete(claim, entry)
    else:
        claim.status = Status.PARTIALLY_PAID
        claim.settled_on = None
        claim.save(update_fields=["status", "settled_on"])


def _pay_full_by_category(claim, account, day, payment_method):
    """Remboursement intégral d'un coup : une écriture par catégorie (comportement historique)."""
    lines_by_category = defaultdict(list)
    for line in claim.lines.select_related("category", "receipt"):
        lines_by_category[line.category].append(line)

    last_entry = None
    for category, lines in lines_by_category.items():
        amount = sum((line.amount for line in lines), ZERO)
        entry = Transaction(
            date=day,
            account=account,
            kind=Kind.EXPENSE,
            category=category,
            amount=amount,
            label=f"Remboursement {claim.number} – {claim.title}"[:200],
            payee=claim.requester_display,
            payment_method=payment_method,
            reference=claim.number,
        )
        try:
            entry.full_clean()
        except ValidationError as error:
            raise ClaimError(" ".join(error.messages)) from error
        entry.save()
        ClaimPayment.objects.create(claim=claim, transaction=entry, amount=amount, date=day)
        for line in lines:
            line.transaction = entry
            line.save(update_fields=["transaction"])
            if line.receipt:
                line.receipt.transaction = entry
                line.receipt.save(update_fields=["transaction"])
        last_entry = entry

    claim.status = Status.PAID
    claim.settled_on = day
    claim.save(update_fields=["status", "settled_on"])
    return last_entry


def waive(claim, user, day):
    """The volunteer gives up the reimbursement: no money moves, the amount counts as a gift."""
    _require_status(claim, Status.APPROVED)
    if claim.payments.exists():
        raise ClaimError(
            "Impossible d'abandonner une note déjà partiellement remboursée. "
            "Terminez les remboursements ou contactez un administrateur."
        )
    claim.status = Status.WAIVED
    claim.settled_on = day
    if not claim.reviewed_by:
        claim.reviewed_by = user
    claim.save()
