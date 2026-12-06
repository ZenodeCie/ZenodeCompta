from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Sum

from claims.models import ExpenseClaim
from treasury.models import ZERO, Kind, Transaction


@dataclass
class IncomeStatement:
    fiscal_year: object
    income: list = field(default_factory=list)
    expenses: list = field(default_factory=list)
    waived_claims: list = field(default_factory=list)

    @property
    def total_income(self):
        return sum((amount for _, amount in self.income), ZERO)

    @property
    def total_expenses(self):
        return sum((amount for _, amount in self.expenses), ZERO)

    @property
    def result(self):
        return self.total_income - self.total_expenses

    @property
    def total_waived(self):
        return sum((claim.amount for claim in self.waived_claims), ZERO)


def transactions_in(fiscal_year):
    return Transaction.objects.filter(date__range=(fiscal_year.start_date, fiscal_year.end_date))


def income_statement(fiscal_year):
    statement = IncomeStatement(fiscal_year)
    rows = (
        transactions_in(fiscal_year)
        .values("kind", "category__name")
        .annotate(total=Sum("amount"))
        .order_by("category__name")
    )
    for row in rows:
        entry = (row["category__name"], row["total"] or Decimal("0"))
        if row["kind"] == Kind.INCOME:
            statement.income.append(entry)
        else:
            statement.expenses.append(entry)

    statement.waived_claims = list(
        ExpenseClaim.objects.filter(
            status=ExpenseClaim.Status.WAIVED,
            settled_on__range=(fiscal_year.start_date, fiscal_year.end_date),
        )
        .select_related("requester")
        .annotate(amount=Sum("lines__amount"))
    )
    return statement


def missing_receipts(fiscal_year=None):
    transactions = Transaction.objects.filter(receipts__isnull=True)
    if fiscal_year:
        transactions = transactions.filter(
            date__range=(fiscal_year.start_date, fiscal_year.end_date)
        )
    return transactions.select_related("account", "category")
