from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils.formats import date_format
from django.utils.text import capfirst

from claims.models import ExpenseClaim
from treasury.models import (
    ZERO,
    Account,
    FiscalYear,
    Kind,
    RecurringPayment,
    Transaction,
    Transfer,
)
from treasury.statements import account_statement

SETTLED_STATUSES = (
    ExpenseClaim.Status.PAID,
    ExpenseClaim.Status.PARTIALLY_PAID,
    ExpenseClaim.Status.WAIVED,
    ExpenseClaim.Status.REJECTED,
)
OPEN_STATUSES = (
    ExpenseClaim.Status.SUBMITTED,
    ExpenseClaim.Status.APPROVED,
    ExpenseClaim.Status.PARTIALLY_PAID,
)
TRANSFER_CATEGORY = "Virement interne"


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


@dataclass
class CategoryAmount:
    name: str
    amount: Decimal
    share: Decimal


@dataclass
class MonthRow:
    label: str
    start: date
    end: date
    income: Decimal
    expenses: Decimal

    @property
    def result(self):
        return self.income - self.expenses


@dataclass
class AccountRow:
    account: object
    opening: Decimal
    income: Decimal
    expenses: Decimal
    transfers_in: Decimal
    transfers_out: Decimal
    closing: Decimal
    statement: object

    @property
    def net_transfers(self):
        return self.transfers_in - self.transfers_out


@dataclass
class ClaimBucket:
    status: str
    label: str
    count: int
    amount: Decimal
    claims: list


@dataclass
class YearTotals:
    fiscal_year: object
    total_income: Decimal
    total_expenses: Decimal
    result: Decimal


@dataclass
class FiscalReport:
    fiscal_year: object
    statement: IncomeStatement
    accounts: list
    months: list
    previous: YearTotals | None
    journal: list
    transfers: list
    missing: list
    unreconciled: list
    claim_buckets: list
    open_claims: list
    recurring: list

    @property
    def opening_treasury(self):
        return sum((row.opening for row in self.accounts), ZERO)

    @property
    def closing_treasury(self):
        return sum((row.closing for row in self.accounts), ZERO)

    @property
    def treasury_variation(self):
        return self.closing_treasury - self.opening_treasury

    @property
    def treasury_income(self):
        return sum((row.income for row in self.accounts), ZERO)

    @property
    def treasury_expenses(self):
        return sum((row.expenses for row in self.accounts), ZERO)

    @property
    def treasury_transfers(self):
        return sum((row.net_transfers for row in self.accounts), ZERO)

    @property
    def transaction_count(self):
        return len(self.journal)

    @property
    def with_receipt_count(self):
        return sum(1 for entry in self.journal if entry.receipts.all())

    @property
    def reconciled_count(self):
        return sum(1 for entry in self.journal if entry.reconciled)

    @property
    def receipt_count(self):
        return sum(len(entry.receipts.all()) for entry in self.journal)

    @property
    def receipt_rate(self):
        return percent(self.with_receipt_count, self.transaction_count)

    @property
    def reconciled_rate(self):
        return percent(self.reconciled_count, self.transaction_count)

    @property
    def month_peak(self):
        peak = ZERO
        for month in self.months:
            peak = max(peak, month.income, month.expenses)
        return peak

    @property
    def income_shares(self):
        return shares(self.statement.income, self.statement.total_income)

    @property
    def expense_shares(self):
        return shares(self.statement.expenses, self.statement.total_expenses)

    @property
    def open_claims_amount(self):
        return sum((claim_amount(claim) for claim in self.open_claims), ZERO)

    @property
    def income_delta(self):
        if self.previous is None:
            return None
        return self.statement.total_income - self.previous.total_income

    @property
    def expense_delta(self):
        if self.previous is None:
            return None
        return self.statement.total_expenses - self.previous.total_expenses

    @property
    def result_delta(self):
        if self.previous is None:
            return None
        return self.statement.result - self.previous.result


def percent(part, whole):
    if not whole:
        return ZERO
    return (Decimal(part) / Decimal(whole) * Decimal(100)).quantize(Decimal("0.1"))


def shares(rows, total):
    return [CategoryAmount(name, amount, percent(amount, total)) for name, amount in rows]


def claim_amount(claim):
    value = getattr(claim, "amount", None)
    if value is None:
        return ZERO
    return Decimal(value).quantize(Decimal("0.01"))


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


def month_spans(start, end):
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        if cursor.month == 12:
            next_month = date(cursor.year + 1, 1, 1)
        else:
            next_month = date(cursor.year, cursor.month + 1, 1)
        month_end = next_month - timedelta(days=1)
        yield cursor, max(cursor, start), min(month_end, end)
        cursor = next_month


def _split_statement(statement):
    income = expenses = transfers_in = transfers_out = ZERO
    for line in statement.lines:
        if line.category == TRANSFER_CATEGORY:
            transfers_in += line.credit
            transfers_out += line.debit
        else:
            income += line.credit
            expenses += line.debit
    return income, expenses, transfers_in, transfers_out


def _account_rows(fiscal_year):
    rows = []
    accounts = Account.objects.filter(opening_date__lte=fiscal_year.end_date).order_by(
        "-is_active", "name"
    )
    for account in accounts:
        statement = account_statement(
            account, start=fiscal_year.start_date, end=fiscal_year.end_date
        )
        income, expenses, transfers_in, transfers_out = _split_statement(statement)
        rows.append(
            AccountRow(
                account=account,
                opening=statement.opening,
                income=income,
                expenses=expenses,
                transfers_in=transfers_in,
                transfers_out=transfers_out,
                closing=statement.closing,
                statement=statement,
            )
        )
    return rows


def _months(fiscal_year, journal):
    totals = {}
    for entry in journal:
        key = (entry.date.year, entry.date.month)
        income, expenses = totals.get(key, (ZERO, ZERO))
        if entry.is_income:
            income += entry.amount
        else:
            expenses += entry.amount
        totals[key] = (income, expenses)

    rows = []
    for cursor, start, end in month_spans(fiscal_year.start_date, fiscal_year.end_date):
        income, expenses = totals.get((cursor.year, cursor.month), (ZERO, ZERO))
        rows.append(
            MonthRow(
                label=capfirst(date_format(cursor, "F Y")),
                start=start,
                end=end,
                income=income,
                expenses=expenses,
            )
        )
    return rows


def _previous_year(fiscal_year):
    previous = (
        FiscalYear.objects.filter(end_date=fiscal_year.start_date - timedelta(days=1))
        .order_by("-start_date")
        .first()
    )
    if previous is None:
        return None
    statement = income_statement(previous)
    return YearTotals(
        fiscal_year=previous,
        total_income=statement.total_income,
        total_expenses=statement.total_expenses,
        result=statement.result,
    )


def _claim_buckets(fiscal_year):
    settled = list(
        ExpenseClaim.objects.filter(
            settled_on__range=(fiscal_year.start_date, fiscal_year.end_date),
        )
        .exclude(status=ExpenseClaim.Status.DRAFT)
        .select_related("requester")
        .annotate(amount=Sum("lines__amount"))
        .order_by("settled_on", "id")
    )
    grouped = {}
    for claim in settled:
        grouped.setdefault(claim.status, []).append(claim)

    buckets = []
    seen = set(SETTLED_STATUSES)
    ordered = list(SETTLED_STATUSES) + [status for status in grouped if status not in seen]
    for status in ordered:
        claims = grouped.get(status, [])
        if not claims:
            continue
        buckets.append(
            ClaimBucket(
                status=status,
                label=ExpenseClaim.Status(status).label,
                count=len(claims),
                amount=sum((claim_amount(claim) for claim in claims), ZERO),
                claims=claims,
            )
        )
    return buckets, {claim.pk for claim in settled}


def _open_claims(settled_ids):
    claims = (
        ExpenseClaim.objects.filter(status__in=OPEN_STATUSES)
        .select_related("requester")
        .annotate(amount=Sum("lines__amount"))
        .order_by("submitted_at", "id")
    )
    return [claim for claim in claims if claim.pk not in settled_ids]


def build_fiscal_report(fiscal_year):
    journal = list(
        transactions_in(fiscal_year)
        .select_related("account", "category")
        .prefetch_related("receipts")
        .order_by("date", "id")
    )
    buckets, settled_ids = _claim_buckets(fiscal_year)
    return FiscalReport(
        fiscal_year=fiscal_year,
        statement=income_statement(fiscal_year),
        accounts=_account_rows(fiscal_year),
        months=_months(fiscal_year, journal),
        previous=_previous_year(fiscal_year),
        journal=journal,
        transfers=list(
            Transfer.objects.filter(date__range=(fiscal_year.start_date, fiscal_year.end_date))
            .select_related("from_account", "to_account")
            .order_by("date", "id")
        ),
        missing=[entry for entry in journal if not entry.receipts.all()],
        unreconciled=[entry for entry in journal if not entry.reconciled],
        claim_buckets=buckets,
        open_claims=_open_claims(settled_ids),
        recurring=list(
            RecurringPayment.objects.filter(is_active=True)
            .select_related("account", "category")
            .order_by("next_date", "label")
        ),
    )
