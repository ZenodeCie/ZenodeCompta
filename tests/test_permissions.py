from datetime import date
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from claims.models import ClaimLine, ExpenseClaim
from treasury.models import Kind, Receipt


@pytest.fixture
def receipt_on_claim(member, supplies):
    claim = ExpenseClaim.objects.create(title="Courses", requester=member)
    receipt = Receipt.objects.create(
        file=SimpleUploadedFile("facture.pdf", b"%PDF-1.4"), original_name="facture.pdf"
    )
    ClaimLine.objects.create(
        claim=claim,
        date=date(2026, 5, 2),
        description="Courses",
        category=supplies,
        amount=Decimal("10.00"),
        receipt=receipt,
    )
    return receipt


def test_anonymous_users_are_sent_to_login(client, db):
    response = client.get(reverse("transaction_list"))

    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))


def test_member_cannot_see_the_books(client, member):
    client.force_login(member)

    assert client.get(reverse("transaction_list")).status_code == 403
    assert client.get(reverse("account_list")).status_code == 403
    assert client.get(reverse("income_statement")).status_code == 403


def test_member_dashboard_redirects_to_claims(client, member):
    client.force_login(member)

    response = client.get(reverse("dashboard"))

    assert response.url == reverse("claims:list")


def test_member_only_sees_own_claims(client, member, other_member):
    own = ExpenseClaim.objects.create(title="À moi", requester=member)
    other = ExpenseClaim.objects.create(title="À Bob", requester=other_member)
    client.force_login(member)

    response = client.get(reverse("claims:list"))

    assert list(response.context["claims"]) == [own]
    assert client.get(reverse("claims:detail", args=[other.pk])).status_code == 404


def test_viewer_can_read_but_not_write(client, viewer, bank):
    client.force_login(viewer)

    assert client.get(reverse("transaction_list")).status_code == 200
    assert client.get(reverse("account_detail", args=[bank.pk])).status_code == 200
    assert client.get(reverse("transaction_create")).status_code == 403
    assert client.get(reverse("claims:create")).status_code == 403


def test_receipt_download_is_restricted(client, member, other_member, receipt_on_claim):
    url = reverse("receipt_download", args=[receipt_on_claim.pk])

    client.force_login(other_member)
    assert client.get(url).status_code == 404

    client.force_login(member)
    response = client.get(url)
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"%PDF-1.4"


def test_reconcile_toggle_with_htmx(client, treasurer, bank, dues, add_transaction):
    transaction = add_transaction(bank, Kind.INCOME, "10.00", dues)
    client.force_login(treasurer)

    response = client.post(
        reverse("transaction_toggle_reconciled", args=[transaction.pk]), HTTP_HX_REQUEST="true"
    )

    assert response.status_code == 200
    assert "✓" in response.content.decode()
    transaction.refresh_from_db()
    assert transaction.reconciled


def test_every_page_renders_for_the_treasurer(
    client, treasurer, fiscal_year, bank, cash, dues, add_transaction
):
    transaction = add_transaction(bank, Kind.INCOME, "10.00", dues)
    claim = ExpenseClaim.objects.create(title="Test", requester=treasurer)
    client.force_login(treasurer)

    urls = [
        reverse("dashboard"),
        reverse("transaction_list"),
        reverse("transaction_list") + "?kind=income&reconciled=no",
        reverse("transaction_create"),
        reverse("transaction_detail", args=[transaction.pk]),
        reverse("transaction_update", args=[transaction.pk]),
        reverse("transaction_delete", args=[transaction.pk]),
        reverse("account_list"),
        reverse("account_create"),
        reverse("account_detail", args=[bank.pk]),
        reverse("account_detail", args=[bank.pk]) + "?exercice=tous",
        reverse("account_update", args=[bank.pk]),
        reverse("transfer_list"),
        reverse("transfer_create"),
        reverse("category_list"),
        reverse("category_create"),
        reverse("fiscalyear_list"),
        reverse("fiscalyear_create"),
        reverse("claims:list"),
        reverse("claims:create"),
        reverse("claims:detail", args=[claim.pk]),
        reverse("income_statement"),
        reverse("income_statement_csv"),
        reverse("transactions_csv"),
        reverse("missing_receipts"),
    ]
    for url in urls:
        assert client.get(url).status_code == 200, url
