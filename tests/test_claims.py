from datetime import date
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from claims import services
from claims.models import ClaimLine, ClaimPayment, ExpenseClaim
from reports.statements import income_statement
from treasury.models import Kind, PaymentMethod, Receipt, Transaction

Status = ExpenseClaim.Status


@pytest.fixture
def claim(member, supplies, travel):
    claim = ExpenseClaim.objects.create(title="Fête de quartier", requester=member)
    receipt = Receipt.objects.create(
        file=SimpleUploadedFile("ticket.pdf", b"%PDF-1.4"), original_name="ticket.pdf"
    )
    ClaimLine.objects.create(
        claim=claim,
        date=date(2026, 5, 2),
        description="Gobelets",
        category=supplies,
        amount=Decimal("12.40"),
        receipt=receipt,
    )
    ClaimLine.objects.create(
        claim=claim,
        date=date(2026, 5, 3),
        description="Nappes",
        category=supplies,
        amount=Decimal("7.60"),
    )
    ClaimLine.objects.create(
        claim=claim,
        date=date(2026, 5, 3),
        description="Essence",
        category=travel,
        amount=Decimal("30.00"),
    )
    return claim


def approved(claim, treasurer):
    services.submit(claim)
    services.approve(claim, treasurer)
    return claim


def test_cannot_submit_an_empty_claim(member):
    claim = ExpenseClaim.objects.create(title="Vide", requester=member)

    with pytest.raises(services.ClaimError):
        services.submit(claim)


def test_claim_total(claim):
    assert claim.total == Decimal("50.00")


def test_cannot_pay_before_approval(claim, bank):
    services.submit(claim)

    with pytest.raises(services.ClaimError):
        services.pay(claim, bank, date(2026, 5, 10), PaymentMethod.TRANSFER)


def test_payment_creates_one_expense_per_category(claim, treasurer, bank, fiscal_year):
    approved(claim, treasurer)

    services.pay(claim, bank, date(2026, 5, 10), PaymentMethod.TRANSFER)

    claim.refresh_from_db()
    assert claim.status == Status.PAID
    assert claim.settled_on == date(2026, 5, 10)
    transactions = Transaction.objects.filter(reference=claim.number).order_by("amount")
    assert [(t.category.name, t.amount) for t in transactions] == [
        ("Achats et fournitures", Decimal("20.00")),
        ("Déplacements et missions", Decimal("30.00")),
    ]
    assert all(t.kind == Kind.EXPENSE and t.payee == "alice" for t in transactions)
    assert bank.balance() == Decimal("950.00")
    assert ClaimPayment.objects.filter(claim=claim).count() == 2


def test_partial_then_full_payment(claim, treasurer, bank, fiscal_year):
    approved(claim, treasurer)

    services.pay(
        claim, bank, date(2026, 5, 10), PaymentMethod.TRANSFER, amount=Decimal("30.00")
    )
    claim.refresh_from_db()
    assert claim.status == Status.PARTIALLY_PAID
    assert claim.amount_paid == Decimal("30.00")
    assert claim.amount_remaining == Decimal("20.00")
    assert bank.balance() == Decimal("970.00")

    services.pay(
        claim, bank, date(2026, 5, 20), PaymentMethod.TRANSFER, amount=Decimal("20.00")
    )
    claim.refresh_from_db()
    assert claim.status == Status.PAID
    assert claim.amount_remaining == Decimal("0.00")
    assert claim.settled_on == date(2026, 5, 20)
    assert ClaimPayment.objects.filter(claim=claim).count() == 2
    assert bank.balance() == Decimal("950.00")


def test_cannot_overpay(claim, treasurer, bank):
    approved(claim, treasurer)
    with pytest.raises(services.ClaimError):
        services.pay(
            claim, bank, date(2026, 5, 10), PaymentMethod.TRANSFER, amount=Decimal("80.00")
        )


def test_payment_moves_receipts_to_the_transaction(claim, treasurer, bank, supplies):
    approved(claim, treasurer)

    services.pay(claim, bank, date(2026, 5, 10), PaymentMethod.TRANSFER)

    expense = Transaction.objects.get(reference=claim.number, category=supplies)
    assert [receipt.original_name for receipt in expense.receipts.all()] == ["ticket.pdf"]


def test_payment_in_closed_year_is_refused(claim, treasurer, bank, fiscal_year):
    approved(claim, treasurer)
    fiscal_year.is_closed = True
    fiscal_year.save()

    with pytest.raises(services.ClaimError):
        services.pay(claim, bank, date(2026, 5, 10), PaymentMethod.TRANSFER)

    claim.refresh_from_db()
    assert claim.status == Status.APPROVED
    assert not Transaction.objects.exists()


def test_waived_claim_moves_no_money_but_counts_as_gift(claim, treasurer, bank, fiscal_year):
    approved(claim, treasurer)

    services.waive(claim, treasurer, date(2026, 6, 1))

    claim.refresh_from_db()
    assert claim.status == Status.WAIVED
    assert not Transaction.objects.exists()
    assert bank.balance() == Decimal("1000.00")
    assert income_statement(fiscal_year).total_waived == Decimal("50.00")


def test_cannot_waive_after_partial_payment(claim, treasurer, bank):
    approved(claim, treasurer)
    services.pay(
        claim, bank, date(2026, 5, 10), PaymentMethod.TRANSFER, amount=Decimal("10.00")
    )
    with pytest.raises(services.ClaimError):
        services.waive(claim, treasurer, date(2026, 6, 1))


def test_rejected_claim_can_be_reopened(claim, treasurer):
    services.submit(claim)
    services.reject(claim, treasurer, "Justificatifs manquants")
    assert claim.review_comment == "Justificatifs manquants"

    services.reopen(claim)

    assert claim.status == Status.DRAFT


def test_member_full_flow_through_views(client, member, treasurer, supplies, bank, fiscal_year):
    client.force_login(member)
    client.post(reverse("claims:create"), {"title": "Réunion", "notes": ""})
    claim = ExpenseClaim.objects.get()
    assert claim.requester == member

    response = client.post(
        reverse("claims:line_add", args=[claim.pk]),
        {
            "date": "2026-05-02",
            "description": "Café",
            "category": supplies.pk,
            "amount": "8.50",
            "receipt_file": SimpleUploadedFile("cafe.jpg", b"jpeg", content_type="image/jpeg"),
        },
    )
    assert response.status_code == 302
    client.post(reverse("claims:action", args=[claim.pk, "soumettre"]))

    client.force_login(treasurer)
    client.post(reverse("claims:action", args=[claim.pk, "valider"]))
    client.post(
        reverse("claims:action", args=[claim.pk, "rembourser"]),
        {
            "account": bank.pk,
            "date": "2026-05-15",
            "payment_method": PaymentMethod.TRANSFER,
            "amount": "8.50",
        },
    )

    claim.refresh_from_db()
    assert claim.status == Status.PAID
    assert bank.balance() == Decimal("991.50")


def test_partial_payment_through_views(client, member, treasurer, claim, bank, fiscal_year):
    approved(claim, treasurer)
    client.force_login(treasurer)
    client.post(
        reverse("claims:action", args=[claim.pk, "rembourser"]),
        {
            "account": bank.pk,
            "date": "2026-05-15",
            "payment_method": PaymentMethod.TRANSFER,
            "amount": "20.00",
        },
    )
    claim.refresh_from_db()
    assert claim.status == Status.PARTIALLY_PAID
    assert claim.amount_remaining == Decimal("30.00")

    client.post(
        reverse("claims:action", args=[claim.pk, "rembourser"]),
        {
            "account": bank.pk,
            "date": "2026-06-01",
            "payment_method": PaymentMethod.TRANSFER,
            "amount": "30.00",
        },
    )
    claim.refresh_from_db()
    assert claim.status == Status.PAID


def test_member_cannot_approve_own_claim(client, member, claim):
    services.submit(claim)
    client.force_login(member)

    response = client.post(reverse("claims:action", args=[claim.pk, "valider"]))

    assert response.status_code == 403
    claim.refresh_from_db()
    assert claim.status == Status.SUBMITTED
