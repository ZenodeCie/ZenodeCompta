from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from .models import ZERO, Kind


@dataclass
class StatementLine:
    date: object
    label: str
    category: str
    credit: Decimal = ZERO
    debit: Decimal = ZERO
    balance: Decimal = ZERO
    url: str = ""
    reconciled: bool | None = None


@dataclass
class Statement:
    opening: Decimal
    lines: list
    closing: Decimal

    @property
    def total_credit(self):
        return sum((line.credit for line in self.lines), ZERO)

    @property
    def total_debit(self):
        return sum((line.debit for line in self.lines), ZERO)


def account_statement(account, start=None, end=None):
    transactions = account.transactions.select_related("category")
    incoming = account.transfers_in.select_related("from_account")
    outgoing = account.transfers_out.select_related("to_account")

    if start:
        transactions = transactions.filter(date__gte=start)
        incoming = incoming.filter(date__gte=start)
        outgoing = outgoing.filter(date__gte=start)
        opening = account.balance(until=start - timedelta(days=1))
    else:
        opening = account.opening_balance
    if end:
        transactions = transactions.filter(date__lte=end)
        incoming = incoming.filter(date__lte=end)
        outgoing = outgoing.filter(date__lte=end)

    lines = []
    for entry in transactions:
        line = StatementLine(
            date=entry.date,
            label=entry.label,
            category=entry.category.name,
            url=entry.get_absolute_url(),
            reconciled=entry.reconciled,
        )
        if entry.kind == Kind.INCOME:
            line.credit = entry.amount
        else:
            line.debit = entry.amount
        lines.append(line)
    for transfer in incoming:
        lines.append(
            StatementLine(
                date=transfer.date,
                label=transfer.label or f"Virement depuis {transfer.from_account}",
                category="Virement interne",
                credit=transfer.amount,
            )
        )
    for transfer in outgoing:
        lines.append(
            StatementLine(
                date=transfer.date,
                label=transfer.label or f"Virement vers {transfer.to_account}",
                category="Virement interne",
                debit=transfer.amount,
            )
        )

    lines.sort(key=lambda line: line.date)
    balance = opening
    for line in lines:
        balance += line.credit - line.debit
        line.balance = balance

    return Statement(opening=opening, lines=lines, closing=balance)
