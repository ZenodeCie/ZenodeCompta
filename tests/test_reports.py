from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from fpdf import FPDF
from PIL import Image
from pypdf import PdfReader, PdfWriter

from claims.models import ClaimLine, ExpenseClaim
from reports.pdf import render_fiscal_pdf
from reports.statements import ZERO, build_fiscal_report, income_statement, missing_receipts
from treasury.models import FiscalYear, Kind, Receipt, RecurringPayment, Transfer


def test_income_statement_groups_by_category(
    fiscal_year, bank, cash, dues, supplies, add_transaction
):
    add_transaction(bank, Kind.INCOME, "100.00", dues)
    add_transaction(cash, Kind.INCOME, "20.00", dues)
    add_transaction(bank, Kind.EXPENSE, "45.00", supplies)
    add_transaction(bank, Kind.INCOME, "999.00", dues, day=date(2025, 6, 1))
    Transfer.objects.create(
        date=date(2026, 4, 1), from_account=cash, to_account=bank, amount=Decimal("20.00")
    )

    statement = income_statement(fiscal_year)

    assert statement.income == [("Cotisations", Decimal("120.00"))]
    assert statement.expenses == [("Achats et fournitures", Decimal("45.00"))]
    assert statement.result == Decimal("75.00")


def test_missing_receipts(fiscal_year, bank, dues, add_transaction):
    transaction = add_transaction(bank, Kind.INCOME, "10.00", dues)

    assert list(missing_receipts(fiscal_year)) == [transaction]


def test_transactions_csv_uses_french_format(client, treasurer, bank, dues, add_transaction):
    add_transaction(bank, Kind.INCOME, "1234.50", dues, label="Cotisations mai")
    client.force_login(treasurer)

    response = client.get(reverse("transactions_csv"))
    content = response.content.decode("utf-8-sig")

    assert response["Content-Type"].startswith("text/csv")
    assert "01/03/2026;Banque;Recette;Cotisations;Cotisations mai" in content
    assert "1234,50" in content


def test_fiscal_report_keeps_transfers_out_of_the_result(
    fiscal_year, bank, cash, dues, supplies, add_transaction
):
    FiscalYear.objects.create(
        label="2025", start_date=date(2025, 1, 1), end_date=date(2025, 12, 31)
    )
    add_transaction(
        bank, Kind.INCOME, "10.00", dues, day=date(2025, 6, 1), label="Ancienne cotisation"
    )
    add_transaction(bank, Kind.INCOME, "100.00", dues, day=date(2026, 3, 2), label="Cotisation")
    add_transaction(
        bank, Kind.EXPENSE, "45.00", supplies, day=date(2026, 3, 3), label="Fournitures"
    )
    Transfer.objects.create(
        date=date(2026, 4, 1),
        from_account=cash,
        to_account=bank,
        amount=Decimal("20.00"),
        label="Dépôt",
    )
    claim = ExpenseClaim.objects.create(
        requester_name="Camille",
        status=ExpenseClaim.Status.WAIVED,
        settled_on=date(2026, 5, 1),
        title="Train",
    )
    ClaimLine.objects.create(
        claim=claim,
        date=date(2026, 5, 1),
        description="Billet",
        category=supplies,
        amount=Decimal("12.00"),
    )
    RecurringPayment.objects.create(
        label="Loyer",
        kind=Kind.EXPENSE,
        account=bank,
        category=supplies,
        amount=Decimal("30.00"),
        start_date=date(2026, 1, 1),
        next_date=date(2026, 6, 1),
    )

    report = build_fiscal_report(fiscal_year)

    assert report.statement.result == Decimal("55.00")
    assert sum((month.income for month in report.months), ZERO) == Decimal("100.00")
    assert sum((month.expenses for month in report.months), ZERO) == Decimal("45.00")
    assert len(report.months) == 12
    march = next(month for month in report.months if month.start.month == 3)
    april = next(month for month in report.months if month.start.month == 4)
    assert march.result == Decimal("55.00")
    assert april.income == ZERO
    assert april.expenses == ZERO

    bank_row = next(row for row in report.accounts if row.account == bank)
    cash_row = next(row for row in report.accounts if row.account == cash)
    assert bank_row.closing == bank.balance(until=fiscal_year.end_date)
    assert cash_row.closing == cash.balance(until=fiscal_year.end_date)
    assert (
        bank_row.opening + bank_row.income - bank_row.expenses + bank_row.net_transfers
        == bank_row.closing
    )
    assert bank_row.transfers_in == Decimal("20.00")
    assert report.closing_treasury == bank_row.closing + cash_row.closing
    assert report.treasury_income == Decimal("100.00")
    assert report.treasury_expenses == Decimal("45.00")
    assert report.treasury_transfers == ZERO
    assert report.previous is not None
    assert report.previous.total_income == Decimal("10.00")
    assert report.income_delta == Decimal("90.00")
    assert len(report.missing) == 2
    assert len(report.unreconciled) == 2
    assert report.receipt_rate == Decimal("0.0")
    assert report.statement.total_waived == Decimal("12.00")
    assert report.claim_buckets[0].label == "Abandon de frais"
    assert report.recurring[0].label == "Loyer"


def _png():
    buffer = BytesIO()
    Image.new("RGB", (40, 30), (180, 40, 90)).save(buffer, format="PNG")
    return buffer.getvalue()


def _pdf():
    document = FPDF()
    document.add_page()
    document.set_font("helvetica", size=16)
    document.cell(40, 10, "Justificatif interne")
    return bytes(document.output())


def _encrypted_pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=220, height=220)
    writer.encrypt("secret")
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _pages(payload):
    return len(PdfReader(BytesIO(payload)).pages)


def _text(payload):
    return "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(payload)).pages)


def test_pdf_includes_figures_and_receipts(fiscal_year, bank, dues, supplies, add_transaction):
    income = add_transaction(bank, Kind.INCOME, "100.00", dues, label="Cotisation")
    expense = add_transaction(bank, Kind.EXPENSE, "45.00", supplies, label="Fournitures")
    Receipt.objects.create(
        transaction=income,
        original_name="recu.png",
        file=SimpleUploadedFile("recu.png", _png(), content_type="image/png"),
    )
    Receipt.objects.create(
        transaction=expense,
        original_name="facture.pdf",
        file=SimpleUploadedFile("facture.pdf", _pdf(), content_type="application/pdf"),
    )
    Receipt.objects.create(
        transaction=expense,
        original_name="illisible.pdf",
        file=SimpleUploadedFile("illisible.pdf", b"pas un pdf", content_type="application/pdf"),
    )
    Receipt.objects.create(
        transaction=expense,
        original_name="secret.pdf",
        file=SimpleUploadedFile("secret.pdf", _encrypted_pdf(), content_type="application/pdf"),
    )
    report = build_fiscal_report(fiscal_year)

    plain = render_fiscal_pdf(report, include_receipts=False)
    full = render_fiscal_pdf(report, include_receipts=True)

    assert plain.startswith(b"%PDF")
    assert full.startswith(b"%PDF")
    assert _pages(full) > _pages(plain)
    text = _text(full)
    assert "Asso Test" in text
    assert "55,00" in text
    assert "n'a pas pu être intégrée" in text


def test_viewer_can_download_report_member_cannot(client, viewer, member, fiscal_year):
    url = reverse("fiscal_report_pdf") + f"?exercice={fiscal_year.pk}"
    client.force_login(viewer)
    response = client.get(url)

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert 'filename="rapport-2026.pdf"' in response["Content-Disposition"]

    client.force_login(member)
    assert client.get(url).status_code == 403

    client.force_login(viewer)
    stats = client.get(reverse("stats") + f"?exercice={fiscal_year.pk}")
    assert stats.status_code == 200
    assert "Statistiques" in stats.content.decode()
