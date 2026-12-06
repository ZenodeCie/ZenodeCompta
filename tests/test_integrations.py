from decimal import Decimal
from unittest.mock import patch

import pytest
from django.urls import reverse

from integrations.crypto import decrypt, encrypt
from integrations.models import ImportedEvent, Integration, Provider, StripeImportMode
from integrations.stripe_sync import (
    StripeError,
    import_paid_invoice,
    import_paid_payout,
    sync_stripe,
)
from reports.statements import missing_receipts
from treasury.models import Category, Kind


@pytest.fixture
def stripe_setup(db, bank):
    category = Category.objects.create(name="Abonnements Stripe", kind=Kind.INCOME)
    integration = Integration.objects.create(
        provider=Provider.STRIPE,
        is_enabled=True,
        label_prefix="Stripe",
        account=bank,
        category=category,
    )
    integration.api_key = "sk_test_example123456"
    integration.webhook_secret = "whsec_example"
    integration.save()
    return integration


def paid_payout(**overrides):
    data = {
        "id": "po_123",
        "status": "paid",
        "amount": 99,
        "currency": "eur",
        "arrival_date": 1772496000,
        "created": 1772496000,
        "statement_descriptor": "ZENODE",
        "description": "STRIPE PAYOUT",
    }
    data.update(overrides)
    return data


def test_secrets_are_encrypted_at_rest(stripe_setup):
    stripe_setup.refresh_from_db()
    assert stripe_setup.api_key_encrypted != "sk_test_example123456"
    assert decrypt(stripe_setup.api_key_encrypted) == "sk_test_example123456"
    assert encrypt("x") != "x"


def test_import_paid_payout_creates_net_income_with_receipt(stripe_setup, bank, fiscal_year):
    event, created = import_paid_payout(stripe_setup, paid_payout())

    assert created
    assert event.transaction.kind == Kind.INCOME
    assert event.transaction.amount == Decimal("0.99")
    assert event.transaction.account == bank
    assert "po_123" in event.transaction.label
    assert event.transaction.receipts.count() == 1
    assert bank.balance() == Decimal("1000.99")
    assert event.transaction not in list(missing_receipts(fiscal_year))


def test_import_is_idempotent(stripe_setup):
    first, created_first = import_paid_payout(stripe_setup, paid_payout())
    second, created_second = import_paid_payout(stripe_setup, paid_payout())

    assert created_first
    assert not created_second
    assert first.pk == second.pk
    assert ImportedEvent.objects.count() == 1


def test_non_eur_payout_is_rejected(stripe_setup):
    with pytest.raises(StripeError):
        import_paid_payout(stripe_setup, paid_payout(currency="usd"))


def test_unpaid_payout_is_ignored(stripe_setup):
    event, created = import_paid_payout(stripe_setup, paid_payout(status="pending"))
    assert event is None
    assert not created


@patch("integrations.stripe_sync.stripe.Payout.list")
def test_sync_respects_payouts_mode(mock_list, stripe_setup):
    payout = paid_payout(id="po_999")
    mock_list.return_value.auto_paging_iter.return_value = [payout]

    created = sync_stripe(stripe_setup, limit=10)

    assert len(created) == 1
    stripe_setup.refresh_from_db()
    assert stripe_setup.last_synced_at is not None


def test_payouts_mode_ignores_invoices(stripe_setup):
    stripe_setup.import_mode = StripeImportMode.PAYOUTS
    stripe_setup.save(update_fields=["import_mode"])
    event, created = import_paid_invoice(
        stripe_setup,
        {
            "id": "in_ignored",
            "number": "X-1",
            "status": "paid",
            "amount_paid": 119,
            "currency": "eur",
            "created": 1772496000,
            "status_transitions": {"paid_at": 1772496000},
        },
    )
    assert event is None
    assert not created


def test_can_switch_to_invoices_mode(stripe_setup, bank):
    stripe_setup.import_mode = StripeImportMode.INVOICES
    stripe_setup.save(update_fields=["import_mode"])
    event, created = import_paid_invoice(
        stripe_setup,
        {
            "id": "in_119",
            "number": "ABC-1",
            "status": "paid",
            "amount_paid": 119,
            "currency": "eur",
            "created": 1772496000,
            "status_transitions": {"paid_at": 1772496000},
        },
    )
    assert created
    assert event.transaction.amount == Decimal("1.19")
    assert event.transaction.receipts.count() == 1
    # payouts disabled in this mode
    ignored, ignored_created = import_paid_payout(stripe_setup, paid_payout(id="po_skip"))
    assert ignored is None
    assert not ignored_created


def test_treasurer_can_open_stripe_settings(client, treasurer, stripe_setup):
    client.force_login(treasurer)
    response = client.get(reverse("integrations:stripe"))
    assert response.status_code == 200
    assert b"payout.paid" in response.content
    assert b"whsec" in response.content or b"Webhook" in response.content


def test_member_cannot_manage_integrations(client, member):
    client.force_login(member)
    assert client.get(reverse("integrations:list")).status_code == 403


def test_webhook_rejects_bad_signature(client, stripe_setup):
    response = client.post(
        reverse("integrations:stripe_webhook"),
        data=b"{}",
        content_type="application/json",
        HTTP_STRIPE_SIGNATURE="bad",
    )
    assert response.status_code == 400


@patch("integrations.stripe_sync.construct_webhook_event")
def test_webhook_imports_payout(mock_construct, client, stripe_setup, bank):
    mock_construct.return_value = {
        "type": "payout.paid",
        "data": {"object": paid_payout(id="po_wh", amount=150)},
    }
    response = client.post(
        reverse("integrations:stripe_webhook"),
        data=b'{"ok":true}',
        content_type="application/json",
        HTTP_STRIPE_SIGNATURE="t=1,v1=abc",
    )
    assert response.status_code == 200
    assert ImportedEvent.objects.filter(external_id="payout:po_wh").exists()
    assert bank.balance() == Decimal("1001.50")
