from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from reports.statements import missing_receipts
from treasury.models import Recurrence, RecurringPayment, Transaction
from treasury.recurring import generate_all_due, generate_occurrence


@pytest.fixture
def rent(db, bank, supplies, fiscal_year):
    return RecurringPayment.objects.create(
        label="Loyer local",
        kind="expense",
        account=bank,
        category=supplies,
        amount=Decimal("450.00"),
        payee="SCI Zenode",
        frequency=Recurrence.MONTHLY,
        start_date=date(2026, 1, 5),
        next_date=date(2026, 1, 5),
    )


def test_member_cannot_manage_recurring(client, member):
    client.force_login(member)
    assert client.get(reverse("recurring_list")).status_code == 403


def test_generate_monthly_occurrences(rent, fiscal_year):
    created = generate_occurrence(rent, until=date(2026, 3, 5))
    assert len(created) == 3
    assert [t.date for t in created] == [
        date(2026, 1, 5),
        date(2026, 2, 5),
        date(2026, 3, 5),
    ]
    rent.refresh_from_db()
    assert rent.next_date == date(2026, 4, 5)
    assert created[0].receipts.count() == 1
    assert created[0] not in list(missing_receipts(fiscal_year))


def test_generate_all_due_button(client, treasurer, rent):
    client.force_login(treasurer)
    response = client.post(reverse("recurring_generate_due"))
    assert response.status_code == 302
    # Today is 2026-12-06 in user_info — many months due from Jan
    assert Transaction.objects.filter(recurring_payment=rent).exists()


def test_create_recurring_via_form(client, treasurer, bank, dues):
    client.force_login(treasurer)
    response = client.post(
        reverse("recurring_create"),
        {
            "label": "Cotisation mensuelle",
            "kind": "income",
            "account": bank.pk,
            "category": dues.pk,
            "amount": "12.00",
            "payee": "",
            "payment_method": "transfer",
            "frequency": Recurrence.MONTHLY,
            "start_date": "2026-06-01",
            "next_date": "",
            "end_date": "",
            "is_active": "on",
            "notes": "",
        },
    )
    assert response.status_code == 302
    payment = RecurringPayment.objects.get(label="Cotisation mensuelle")
    assert payment.next_date == date(2026, 6, 1)
    assert payment.kind == "income"


def test_pause_and_end_date(rent):
    rent.end_date = date(2026, 2, 5)
    rent.save()
    created = generate_occurrence(rent, until=date(2026, 6, 1))
    assert len(created) == 2
    rent.refresh_from_db()
    assert not rent.is_active


def test_generate_all_respects_inactive(rent):
    rent.is_active = False
    rent.save(update_fields=["is_active"])
    assert generate_all_due(until=date(2026, 12, 31)) == []
