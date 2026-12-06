from datetime import date
from decimal import Decimal

from django.urls import reverse

from reports.statements import income_statement, missing_receipts
from treasury.models import Kind, Transfer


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
