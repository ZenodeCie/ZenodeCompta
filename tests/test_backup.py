from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from integrations.crypto import decrypt
from integrations.models import ImportedEvent, Integration, Provider, StripeImportMode
from treasury.backup import export_zip_bytes, import_zip_bytes
from treasury.models import (
    Account,
    Category,
    FiscalYear,
    Kind,
    Organization,
    Receipt,
    RecurringPayment,
    Transaction,
)
from treasury.roles import TREASURER


@pytest.fixture
def rich_instance(db, treasurer, bank, dues, supplies, fiscal_year):
    Organization.objects.filter(pk=1).update(name="Asso Export", is_configured=True)
    txn = Transaction.objects.create(
        account=bank,
        kind=Kind.EXPENSE,
        amount=Decimal("42.50"),
        category=supplies,
        date=date(2026, 2, 10),
        label="Fournitures bureau",
        payee="Papeterie",
    )
    receipt = Receipt(original_name="ticket.pdf", transaction=txn)
    receipt.file.save(
        "ticket.pdf",
        ContentFile(b"%PDF-1.4\nfournitures\n%%EOF\n"),
        save=True,
    )
    RecurringPayment.objects.create(
        label="Loyer",
        kind=Kind.EXPENSE,
        account=bank,
        category=supplies,
        amount=Decimal("500.00"),
        start_date=date(2026, 1, 1),
        next_date=date(2026, 4, 1),
        frequency="monthly",
    )
    integration = Integration.objects.create(
        provider=Provider.STRIPE,
        is_enabled=True,
        account=bank,
        category=dues,
        import_mode=StripeImportMode.PAYOUTS,
        label_prefix="Stripe",
    )
    integration.api_key = "sk_test_backup_secret_key"
    integration.webhook_secret = "whsec_backup_secret"
    integration.save()
    ImportedEvent.objects.create(
        integration=integration,
        external_id="po_backup_1",
        event_type="payout.paid",
        description="Payout test",
        amount=Decimal("100.00"),
        transaction=None,
        raw={"id": "po_backup_1"},
    )
    return {
        "treasurer": treasurer,
        "txn": txn,
        "receipt": receipt,
        "integration": integration,
    }


@pytest.fixture
def sample_backup_bytes(rich_instance):
    return export_zip_bytes()


def test_export_import_roundtrip_preserves_everything(rich_instance):
    raw = export_zip_bytes()
    assert len(raw) > 100

    Organization.objects.filter(pk=1).update(name="À écraser")
    Transaction.objects.all().delete()
    Receipt.objects.all().delete()
    Integration.objects.all().delete()

    import_zip_bytes(raw)

    org = Organization.get()
    assert org.name == "Asso Export"
    assert org.is_configured

    assert User.objects.filter(username="tresorier").exists()
    assert Transaction.objects.filter(label="Fournitures bureau", amount=Decimal("42.50")).exists()
    assert RecurringPayment.objects.filter(label="Loyer", amount=Decimal("500.00")).exists()
    assert FiscalYear.objects.filter(label="2026").exists()
    assert Account.objects.filter(name="Banque").exists()

    receipt = Receipt.objects.get(original_name="ticket.pdf")
    assert receipt.file.read() == b"%PDF-1.4\nfournitures\n%%EOF\n"

    integration = Integration.objects.get(provider=Provider.STRIPE)
    assert decrypt(integration.api_key_encrypted) == "sk_test_backup_secret_key"
    assert decrypt(integration.webhook_secret_encrypted) == "whsec_backup_secret"
    assert ImportedEvent.objects.filter(external_id="po_backup_1").exists()


def test_treasurer_can_download_export(client, rich_instance):
    client.force_login(rich_instance["treasurer"])
    response = client.get(reverse("admin_backup_export"))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/zip"
    assert response.content[:2] == b"PK"


def test_member_cannot_export(client, member, rich_instance):
    client.force_login(member)
    assert client.get(reverse("admin_backup_export")).status_code == 403
    assert client.get(reverse("admin_backup")).status_code == 403


def test_admin_import_restores_and_reconnects(client, rich_instance):
    client.force_login(rich_instance["treasurer"])
    raw = export_zip_bytes()
    Organization.objects.filter(pk=1).update(name="Temporaire")

    response = client.post(
        reverse("admin_backup"),
        {
            "archive": SimpleUploadedFile(
                "backup.zip",
                raw,
                content_type="application/zip",
            ),
            "confirm": "on",
        },
    )
    assert response.status_code == 302
    assert Organization.get().name == "Asso Export"
    assert client.get(reverse("admin_home")).status_code == 200


def test_setup_page_shows_import(client, db, configured_organization):
    Organization.objects.filter(pk=1).update(name="", is_configured=False, configured_at=None)
    response = client.get(reverse("setup"))
    assert response.status_code == 200
    assert "Restaurer une sauvegarde" in response.content.decode()


def test_setup_import_configures_instance(client, sample_backup_bytes, configured_organization):
    Organization.objects.filter(pk=1).update(name="", is_configured=False, configured_at=None)
    User.objects.all().delete()
    Transaction.objects.all().delete()
    Receipt.objects.all().delete()
    RecurringPayment.objects.all().delete()
    Integration.objects.all().delete()
    ImportedEvent.objects.all().delete()
    Category.objects.all().delete()
    Account.objects.all().delete()
    FiscalYear.objects.all().delete()

    response = client.post(
        reverse("setup"),
        {
            "action": "import",
            "archive": SimpleUploadedFile(
                "zenode.zip",
                sample_backup_bytes,
                content_type="application/zip",
            ),
            "confirm": "on",
        },
    )
    assert response.status_code == 302
    assert response["Location"] == "/"
    org = Organization.get()
    assert org.is_configured
    assert org.name == "Asso Export"
    assert User.objects.filter(username="tresorier", groups__name=TREASURER).exists()
    assert client.get("/").status_code == 200
