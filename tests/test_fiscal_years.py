from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from treasury.models import FiscalYear, Kind, Transaction, Transfer


def test_fiscal_years_cannot_overlap(fiscal_year):
    overlapping = FiscalYear(
        label="Décalé", start_date=date(2026, 9, 1), end_date=date(2027, 8, 31)
    )

    with pytest.raises(ValidationError):
        overlapping.full_clean()


def test_current_fiscal_year_falls_back_to_latest(fiscal_year):
    assert FiscalYear.current() == fiscal_year


def test_closed_year_rejects_new_transactions(fiscal_year, bank, dues):
    fiscal_year.is_closed = True
    fiscal_year.save()
    transaction = Transaction(
        account=bank,
        kind=Kind.INCOME,
        amount=Decimal("10.00"),
        category=dues,
        date=date(2026, 6, 1),
        label="Trop tard",
    )

    with pytest.raises(ValidationError) as error:
        transaction.full_clean()
    assert "date" in error.value.message_dict


def test_closed_year_rejects_transfers(fiscal_year, bank, cash):
    fiscal_year.is_closed = True
    fiscal_year.save()
    transfer = Transfer(date=date(2026, 6, 1), from_account=cash, to_account=bank, amount=5)

    with pytest.raises(ValidationError):
        transfer.full_clean()


def test_locked_transaction_cannot_be_edited_or_deleted(
    client, treasurer, fiscal_year, bank, dues, add_transaction
):
    transaction = add_transaction(bank, Kind.INCOME, "10.00", dues)
    fiscal_year.is_closed = True
    fiscal_year.save()
    client.force_login(treasurer)

    response = client.post(
        reverse("transaction_update", args=[transaction.pk]), {"label": "Modifié"}
    )
    assert response.status_code == 302
    response = client.post(reverse("transaction_delete", args=[transaction.pk]))
    assert response.status_code == 302

    transaction.refresh_from_db()
    assert transaction.label == "Opération"


def test_locked_transaction_cannot_be_reconciled(
    client, treasurer, fiscal_year, bank, dues, add_transaction
):
    transaction = add_transaction(bank, Kind.INCOME, "10.00", dues)
    fiscal_year.is_closed = True
    fiscal_year.save()
    client.force_login(treasurer)

    client.post(reverse("transaction_toggle_reconciled", args=[transaction.pk]))

    transaction.refresh_from_db()
    assert not transaction.reconciled


def test_treasurer_can_close_and_reopen(client, treasurer, fiscal_year):
    client.force_login(treasurer)
    url = reverse("fiscalyear_toggle_closed", args=[fiscal_year.pk])

    client.post(url)
    fiscal_year.refresh_from_db()
    assert fiscal_year.is_closed

    client.post(url)
    fiscal_year.refresh_from_db()
    assert not fiscal_year.is_closed
