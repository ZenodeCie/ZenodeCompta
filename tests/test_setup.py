from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from treasury.models import Account, Category, FiscalYear, Organization
from treasury.roles import TREASURER


@pytest.fixture
def unconfigured(db, configured_organization):
    Organization.objects.filter(pk=1).update(name="", is_configured=False, configured_at=None)
    return Organization.get()


def test_unconfigured_redirects_to_setup(client, unconfigured):
    response = client.get("/")
    assert response.status_code == 302
    assert response["Location"] == reverse("setup")


def test_setup_page_renders(client, unconfigured):
    response = client.get(reverse("setup"))
    assert response.status_code == 200
    assert "Première configuration" in response.content.decode()


def test_setup_creates_everything_and_logs_in(client, unconfigured):
    year = date.today().year
    response = client.post(
        reverse("setup"),
        {
            "organization_name": "Zenode Association",
            "username": "admin",
            "first_name": "Ada",
            "last_name": "Lovelace",
            "password1": "SuperSecret123",
            "password2": "SuperSecret123",
            "fiscal_label": str(year),
            "fiscal_start": f"{year}-01-01",
            "fiscal_end": f"{year}-12-31",
            "account_name": "Banque principale",
            "account_type": Account.Type.BANK,
            "account_iban": "FR761234567890",
            "opening_balance": "1500.00",
            "opening_date": f"{year}-01-01",
            "seed_categories": "on",
        },
    )
    assert response.status_code == 302
    assert response["Location"] == "/"

    org = Organization.get()
    assert org.is_configured
    assert org.name == "Zenode Association"

    user = User.objects.get(username="admin")
    assert user.is_superuser
    assert user.groups.filter(name=TREASURER).exists()
    assert FiscalYear.objects.filter(label=str(year)).exists()
    account = Account.objects.get(name="Banque principale")
    assert account.opening_balance == Decimal("1500.00")
    assert Category.objects.filter(name="Cotisations").exists()

    # Authenticated session after setup
    dash = client.get("/")
    assert dash.status_code == 200


def test_configured_cannot_reopen_setup(client, configured_organization):
    response = client.get(reverse("setup"))
    assert response.status_code == 302
    assert response["Location"] == "/"
