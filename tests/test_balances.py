from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from treasury.models import Kind, Transaction, Transfer
from treasury.statements import account_statement


def test_balance_starts_with_opening_balance(bank):
    assert bank.balance() == Decimal("1000.00")


def test_balance_adds_income_and_subtracts_expenses(bank, dues, supplies, add_transaction):
    add_transaction(bank, Kind.INCOME, "250.00", dues)
    add_transaction(bank, Kind.EXPENSE, "80.50", supplies)

    assert bank.balance() == Decimal("1169.50")


def test_balance_until_ignores_later_entries(bank, dues, add_transaction):
    add_transaction(bank, Kind.INCOME, "100.00", dues, day=date(2026, 1, 10))
    add_transaction(bank, Kind.INCOME, "100.00", dues, day=date(2026, 2, 10))

    assert bank.balance(until=date(2026, 1, 31)) == Decimal("1100.00")


def test_transfer_moves_money_between_accounts(bank, cash):
    Transfer.objects.create(
        date=date(2026, 4, 1), from_account=cash, to_account=bank, amount=Decimal("30.00")
    )

    assert cash.balance() == Decimal("20.00")
    assert bank.balance() == Decimal("1030.00")


def test_transfer_requires_two_different_accounts(bank):
    transfer = Transfer(date=date(2026, 4, 1), from_account=bank, to_account=bank, amount=1)

    with pytest.raises(ValidationError):
        transfer.full_clean()


def test_transaction_category_must_match_kind(bank, supplies):
    transaction = Transaction(
        account=bank,
        kind=Kind.INCOME,
        amount=Decimal("10.00"),
        category=supplies,
        date=date(2026, 3, 1),
        label="Erreur",
    )

    with pytest.raises(ValidationError) as error:
        transaction.full_clean()
    assert "category" in error.value.message_dict


def test_statement_running_balance(bank, cash, dues, supplies, add_transaction):
    add_transaction(bank, Kind.INCOME, "200.00", dues, day=date(2026, 1, 5))
    add_transaction(bank, Kind.EXPENSE, "50.00", supplies, day=date(2026, 2, 5))
    Transfer.objects.create(
        date=date(2026, 3, 5), from_account=cash, to_account=bank, amount=Decimal("25.00")
    )

    statement = account_statement(bank)

    assert [line.balance for line in statement.lines] == [
        Decimal("1200.00"),
        Decimal("1150.00"),
        Decimal("1175.00"),
    ]
    assert statement.closing == bank.balance()


def test_statement_on_a_period_starts_from_previous_balance(bank, dues, add_transaction):
    add_transaction(bank, Kind.INCOME, "300.00", dues, day=date(2025, 12, 15))
    add_transaction(bank, Kind.INCOME, "10.00", dues, day=date(2026, 1, 15))

    statement = account_statement(bank, date(2026, 1, 1), date(2026, 12, 31))

    assert statement.opening == Decimal("1300.00")
    assert len(statement.lines) == 1
    assert statement.closing == Decimal("1310.00")
