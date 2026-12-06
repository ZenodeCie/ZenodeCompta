from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group, User

from treasury.models import Account, Category, FiscalYear, Kind, Organization, Transaction
from treasury.roles import MEMBER, TREASURER, VIEWER


@pytest.fixture(autouse=True)
def configured_organization(db):
    """Most tests assume the instance is already set up."""
    org = Organization.get()
    org.name = "Asso Test"
    org.is_configured = True
    org.save(update_fields=["name", "is_configured"])
    return org


def make_user(username, role=None):
    user = User.objects.create_user(username, password="secret")
    if role:
        user.groups.add(Group.objects.get(name=role))
    return user


@pytest.fixture
def treasurer(db):
    return make_user("tresorier", TREASURER)


@pytest.fixture
def member(db):
    return make_user("alice", MEMBER)


@pytest.fixture
def other_member(db):
    return make_user("bob", MEMBER)


@pytest.fixture
def viewer(db):
    return make_user("verificateur", VIEWER)


@pytest.fixture
def fiscal_year(db):
    return FiscalYear.objects.create(
        label="2026", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
    )


@pytest.fixture
def bank(db):
    return Account.objects.create(
        name="Banque", opening_balance=Decimal("1000.00"), opening_date=date(2025, 1, 1)
    )


@pytest.fixture
def cash(db):
    return Account.objects.create(
        name="Caisse",
        type=Account.Type.CASH,
        opening_balance=Decimal("50.00"),
        opening_date=date(2025, 1, 1),
    )


@pytest.fixture
def dues(db):
    return Category.objects.create(name="Cotisations", kind=Kind.INCOME)


@pytest.fixture
def supplies(db):
    return Category.objects.create(name="Achats et fournitures", kind=Kind.EXPENSE)


@pytest.fixture
def travel(db):
    return Category.objects.create(name="Déplacements et missions", kind=Kind.EXPENSE)


@pytest.fixture
def add_transaction(db):
    def add(account, kind, amount, category, day=date(2026, 3, 1), label="Opération"):
        return Transaction.objects.create(
            account=account,
            kind=kind,
            amount=Decimal(amount),
            category=category,
            date=day,
            label=label,
        )

    return add
