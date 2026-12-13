import csv

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render

from claims.models import ExpenseClaim
from treasury.forms import TransactionFilterForm
from treasury.models import ZERO, Account, FiscalYear, Kind, Transaction
from treasury.roles import can_view_books, require
from treasury.views import selected_fiscal_year

from .pdf import render_fiscal_pdf, report_filename
from .statements import build_fiscal_report, income_statement, missing_receipts


def decimal_fr(value):
    return f"{value:.2f}".replace(".", ",")


def csv_response(filename):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    # Excel needs the BOM to detect UTF-8, and a semicolon because of the decimal comma.
    response.write("\ufeff")
    return response, csv.writer(response, delimiter=";")


@login_required
def dashboard(request):
    if not can_view_books(request.user):
        return redirect("claims:list")

    accounts = list(Account.objects.filter(is_active=True))
    for account in accounts:
        account.current_balance = account.balance()

    fiscal_year = FiscalYear.current()
    pending_claims = (
        ExpenseClaim.objects.filter(
            status__in=[ExpenseClaim.Status.SUBMITTED, ExpenseClaim.Status.APPROVED]
        )
        .select_related("requester")
        .order_by("submitted_at")
    )
    return render(
        request,
        "reports/dashboard.html",
        {
            "accounts": accounts,
            "treasury_total": sum((account.current_balance for account in accounts), ZERO),
            "fiscal_year": fiscal_year,
            "statement": income_statement(fiscal_year) if fiscal_year else None,
            "pending_claims": pending_claims,
            "missing_count": missing_receipts(fiscal_year).count(),
            "recent": Transaction.objects.select_related("account", "category")[:10],
        },
    )


@require(can_view_books)
def income_statement_view(request):
    fiscal_year = selected_fiscal_year(request) or FiscalYear.current()
    return render(
        request,
        "reports/income_statement.html",
        {
            "fiscal_year": fiscal_year,
            "fiscal_years": FiscalYear.objects.all(),
            "statement": income_statement(fiscal_year) if fiscal_year else None,
        },
    )


@require(can_view_books)
def income_statement_csv(request):
    fiscal_year = selected_fiscal_year(request) or FiscalYear.current()
    if fiscal_year is None:
        return redirect("income_statement")
    statement = income_statement(fiscal_year)

    response, writer = csv_response(f"compte-de-resultat-{fiscal_year.label}.csv")
    writer.writerow(["Sens", "Catégorie", "Montant"])
    for name, amount in statement.income:
        writer.writerow([Kind.INCOME.label, name, decimal_fr(amount)])
    for name, amount in statement.expenses:
        writer.writerow([Kind.EXPENSE.label, name, decimal_fr(amount)])
    writer.writerow([])
    writer.writerow(["", "Total recettes", decimal_fr(statement.total_income)])
    writer.writerow(["", "Total dépenses", decimal_fr(statement.total_expenses)])
    writer.writerow(["", "Résultat", decimal_fr(statement.result)])
    if statement.waived_claims:
        writer.writerow(["", "Abandons de frais", decimal_fr(statement.total_waived)])
    return response


@require(can_view_books)
def transactions_csv(request):
    form = TransactionFilterForm(request.GET or None)
    transactions = form.filter(Transaction.objects.all())
    transactions = transactions.select_related("account", "category").order_by("date", "id")

    response, writer = csv_response("operations.csv")
    writer.writerow(
        [
            "Date",
            "Compte",
            "Sens",
            "Catégorie",
            "Libellé",
            "Tiers",
            "Moyen de paiement",
            "N° de pièce",
            "Recette",
            "Dépense",
            "Pointée",
        ]
    )
    for entry in transactions:
        writer.writerow(
            [
                entry.date.strftime("%d/%m/%Y"),
                entry.account.name,
                entry.get_kind_display(),
                entry.category.name,
                entry.label,
                entry.payee,
                entry.get_payment_method_display(),
                entry.reference,
                decimal_fr(entry.amount) if entry.is_income else "",
                "" if entry.is_income else decimal_fr(entry.amount),
                "oui" if entry.reconciled else "non",
            ]
        )
    return response


@require(can_view_books)
def stats_view(request):
    fiscal_year = selected_fiscal_year(request) or FiscalYear.current()
    return render(
        request,
        "reports/stats.html",
        {
            "fiscal_year": fiscal_year,
            "fiscal_years": FiscalYear.objects.all(),
            "report": build_fiscal_report(fiscal_year) if fiscal_year else None,
        },
    )


@require(can_view_books)
def fiscal_report_pdf(request):
    fiscal_year = selected_fiscal_year(request) or FiscalYear.current()
    if fiscal_year is None:
        return redirect("income_statement")
    include_receipts = request.GET.get("pieces", "1") != "0"
    payload = render_fiscal_pdf(build_fiscal_report(fiscal_year), include_receipts=include_receipts)
    response = HttpResponse(payload, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{report_filename(fiscal_year.label)}"'
    return response


@require(can_view_books)
def missing_receipts_view(request):
    fiscal_year = selected_fiscal_year(request)
    return render(
        request,
        "reports/missing_receipts.html",
        {
            "fiscal_year": fiscal_year,
            "fiscal_years": FiscalYear.objects.all(),
            "transactions": missing_receipts(fiscal_year),
        },
    )
