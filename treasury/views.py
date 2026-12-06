from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from .forms import (
    AccountForm,
    CategoryForm,
    FiscalYearForm,
    ReceiptForm,
    RecurringPaymentForm,
    TransactionFilterForm,
    TransactionForm,
    TransferForm,
)
from .models import (
    LOCKED_MESSAGE,
    ZERO,
    Account,
    Category,
    FiscalYear,
    Kind,
    Receipt,
    RecurringPayment,
    Transaction,
    Transfer,
    mark_locked,
    total,
)
from .recurring import generate_all_due, generate_occurrence
from .roles import BooksReadMixin, BooksWriteMixin, can_edit_books, can_view_books, require
from .statements import account_statement

ALL_YEARS = "tous"


def selected_fiscal_year(request):
    value = request.GET.get("exercice")
    if value == ALL_YEARS:
        return None
    if value:
        return get_object_or_404(FiscalYear, pk=value)
    return FiscalYear.current()


class FormPageMixin:
    template_name = "form.html"
    title = ""
    cancel_url = None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.get_title()
        context["cancel_url"] = self.get_cancel_url()
        return context

    def get_title(self):
        return self.title

    def get_cancel_url(self):
        return self.cancel_url


class UnlockedRequiredMixin:
    def dispatch(self, request, *args, **kwargs):
        entry = self.get_object()
        if entry.is_locked:
            messages.error(request, LOCKED_MESSAGE)
            return redirect(self.get_cancel_url())
        return super().dispatch(request, *args, **kwargs)


# Operations


class TransactionListView(BooksReadMixin, ListView):
    template_name = "treasury/transaction_list.html"
    paginate_by = 50

    def get_queryset(self):
        self.filter_form = TransactionFilterForm(self.request.GET or None)
        self.filtered = self.filter_form.filter(Transaction.objects.all())
        return (
            self.filtered.select_related("account", "category")
            .annotate(receipt_count=Count("receipts"))
            .order_by("-date", "-id")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        mark_locked(context["object_list"])
        income = total(self.filtered.filter(kind=Kind.INCOME))
        expenses = total(self.filtered.filter(kind=Kind.EXPENSE))
        query = self.request.GET.copy()
        query.pop("page", None)
        context.update(
            filter_form=self.filter_form,
            total_income=income,
            total_expenses=expenses,
            net=income - expenses,
            querystring=query.urlencode(),
        )
        return context


class TransactionDetailView(BooksReadMixin, DetailView):
    model = Transaction
    template_name = "treasury/transaction_detail.html"

    def get_queryset(self):
        return Transaction.objects.select_related("account", "category")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        transaction = self.object
        transaction.locked = transaction.is_locked
        context["receipts"] = transaction.receipts.all()
        context["receipt_form"] = ReceiptForm()
        context["claim_lines"] = transaction.claim_lines.select_related("claim")
        return context


class TransactionCreateView(BooksWriteMixin, FormPageMixin, CreateView):
    model = Transaction
    form_class = TransactionForm
    title = "Nouvelle opération"
    cancel_url = reverse_lazy("transaction_list")
    extra_context = {"save_another": True}

    def get_initial(self):
        initial = {"date": timezone.localdate()}
        if "compte" in self.request.GET:
            initial["account"] = self.request.GET["compte"]
        if self.request.GET.get("sens") in Kind.values:
            initial["kind"] = self.request.GET["sens"]
        return initial

    def form_valid(self, form):
        messages.success(self.request, "Opération enregistrée.")
        return super().form_valid(form)

    def get_success_url(self):
        if "_another" in self.request.POST:
            return reverse("transaction_create")
        return reverse("transaction_list")


class TransactionUpdateView(BooksWriteMixin, UnlockedRequiredMixin, FormPageMixin, UpdateView):
    model = Transaction
    form_class = TransactionForm

    def get_title(self):
        return f"Modifier l'opération « {self.object.label} »"

    def get_cancel_url(self):
        return self.get_object().get_absolute_url()

    def form_valid(self, form):
        messages.success(self.request, "Opération mise à jour.")
        return super().form_valid(form)


class TransactionDeleteView(BooksWriteMixin, UnlockedRequiredMixin, FormPageMixin, DeleteView):
    model = Transaction
    template_name = "confirm_delete.html"
    success_url = reverse_lazy("transaction_list")

    def get_cancel_url(self):
        return self.get_object().get_absolute_url()

    def form_valid(self, form):
        linked = self.object.claim_lines.exists() or hasattr(self.object, "claim_payment")
        if linked:
            messages.error(
                self.request,
                "Cette opération rembourse une note de frais, elle ne peut pas être supprimée.",
            )
            return redirect(self.object)
        messages.success(self.request, "Opération supprimée.")
        return super().form_valid(form)


@require_POST
@require(can_edit_books)
def transaction_toggle_reconciled(request, pk):
    transaction = get_object_or_404(Transaction, pk=pk)
    if transaction.is_locked:
        messages.error(request, LOCKED_MESSAGE)
        return redirect(transaction)
    transaction.reconciled = not transaction.reconciled
    transaction.save(update_fields=["reconciled"])
    if request.headers.get("HX-Request"):
        transaction.locked = False
        return render(request, "treasury/_reconciled.html", {"transaction": transaction})
    return redirect(request.POST.get("next") or transaction.get_absolute_url())


# Receipts


@require_POST
@require(can_edit_books)
def receipt_upload(request, pk):
    transaction = get_object_or_404(Transaction, pk=pk)
    if transaction.is_locked:
        messages.error(request, LOCKED_MESSAGE)
        return redirect(transaction)
    form = ReceiptForm(request.POST, request.FILES)
    if form.is_valid():
        file = form.cleaned_data["file"]
        Receipt.objects.create(transaction=transaction, file=file, original_name=file.name)
        messages.success(request, "Justificatif ajouté.")
    else:
        for error in form.errors.get("file", []):
            messages.error(request, error)
    return redirect(transaction)


@login_required
def receipt_download(request, pk):
    receipts = Receipt.objects.all()
    if not can_view_books(request.user):
        receipts = receipts.filter(claim_line__claim__requester=request.user)
    receipt = get_object_or_404(receipts, pk=pk)
    try:
        file = receipt.file.open("rb")
    except FileNotFoundError as error:
        raise Http404("Fichier introuvable.") from error
    return FileResponse(file, filename=receipt.original_name)


@require_POST
@require(can_edit_books)
def receipt_delete(request, pk):
    receipt = get_object_or_404(Receipt.objects.select_related("transaction"), pk=pk)
    transaction = receipt.transaction
    if transaction is None:
        raise Http404
    if transaction.is_locked:
        messages.error(request, LOCKED_MESSAGE)
    else:
        receipt.delete()
        messages.success(request, "Justificatif supprimé.")
    return redirect(transaction)


# Accounts


class AccountListView(BooksReadMixin, ListView):
    model = Account
    template_name = "treasury/account_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        accounts = list(context["object_list"])
        for account in accounts:
            account.current_balance = account.balance()
        context["accounts"] = accounts
        context["grand_total"] = sum(
            (account.current_balance for account in accounts if account.is_active), ZERO
        )
        return context


class AccountDetailView(BooksReadMixin, DetailView):
    model = Account
    template_name = "treasury/account_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        fiscal_year = selected_fiscal_year(self.request)
        if fiscal_year:
            statement = account_statement(self.object, fiscal_year.start_date, fiscal_year.end_date)
        else:
            statement = account_statement(self.object)
        context.update(
            fiscal_year=fiscal_year,
            fiscal_years=FiscalYear.objects.all(),
            statement=statement,
            current_balance=self.object.balance(),
        )
        return context


class AccountCreateView(BooksWriteMixin, FormPageMixin, CreateView):
    model = Account
    form_class = AccountForm
    title = "Nouveau compte"
    cancel_url = reverse_lazy("account_list")
    initial = {"opening_date": timezone.localdate}

    def form_valid(self, form):
        messages.success(self.request, "Compte créé.")
        return super().form_valid(form)


class AccountUpdateView(BooksWriteMixin, FormPageMixin, UpdateView):
    model = Account
    form_class = AccountForm

    def get_title(self):
        return f"Modifier le compte « {self.object} »"

    def get_cancel_url(self):
        return self.object.get_absolute_url()

    def form_valid(self, form):
        messages.success(self.request, "Compte mis à jour.")
        return super().form_valid(form)


# Internal transfers


class TransferListView(BooksReadMixin, ListView):
    template_name = "treasury/transfer_list.html"
    paginate_by = 50

    def get_queryset(self):
        return Transfer.objects.select_related("from_account", "to_account")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        mark_locked(context["object_list"])
        return context


class TransferCreateView(BooksWriteMixin, FormPageMixin, CreateView):
    model = Transfer
    form_class = TransferForm
    title = "Nouveau virement interne"
    cancel_url = reverse_lazy("transfer_list")
    success_url = reverse_lazy("transfer_list")
    initial = {"date": timezone.localdate}

    def form_valid(self, form):
        messages.success(self.request, "Virement enregistré.")
        return super().form_valid(form)


class TransferUpdateView(BooksWriteMixin, UnlockedRequiredMixin, FormPageMixin, UpdateView):
    model = Transfer
    form_class = TransferForm
    title = "Modifier le virement"
    cancel_url = reverse_lazy("transfer_list")
    success_url = reverse_lazy("transfer_list")

    def form_valid(self, form):
        messages.success(self.request, "Virement mis à jour.")
        return super().form_valid(form)


class TransferDeleteView(BooksWriteMixin, UnlockedRequiredMixin, FormPageMixin, DeleteView):
    model = Transfer
    template_name = "confirm_delete.html"
    cancel_url = reverse_lazy("transfer_list")
    success_url = reverse_lazy("transfer_list")

    def form_valid(self, form):
        messages.success(self.request, "Virement supprimé.")
        return super().form_valid(form)


# Settings: categories and fiscal years


class CategoryListView(BooksWriteMixin, ListView):
    template_name = "treasury/category_list.html"

    def get_queryset(self):
        return Category.objects.annotate(usage=Count("transactions"))


class CategoryCreateView(BooksWriteMixin, FormPageMixin, CreateView):
    model = Category
    form_class = CategoryForm
    title = "Nouvelle catégorie"
    cancel_url = reverse_lazy("category_list")
    success_url = reverse_lazy("category_list")


class CategoryUpdateView(BooksWriteMixin, FormPageMixin, UpdateView):
    model = Category
    form_class = CategoryForm
    title = "Modifier la catégorie"
    cancel_url = reverse_lazy("category_list")
    success_url = reverse_lazy("category_list")


class FiscalYearListView(BooksWriteMixin, ListView):
    model = FiscalYear
    template_name = "treasury/fiscalyear_list.html"


class FiscalYearCreateView(BooksWriteMixin, FormPageMixin, CreateView):
    model = FiscalYear
    form_class = FiscalYearForm
    title = "Nouvel exercice"
    cancel_url = reverse_lazy("fiscalyear_list")
    success_url = reverse_lazy("fiscalyear_list")

    def get_initial(self):
        year = timezone.localdate().year
        return {
            "label": str(year),
            "start_date": f"{year}-01-01",
            "end_date": f"{year}-12-31",
        }


class FiscalYearUpdateView(BooksWriteMixin, FormPageMixin, UpdateView):
    model = FiscalYear
    form_class = FiscalYearForm
    title = "Modifier l'exercice"
    cancel_url = reverse_lazy("fiscalyear_list")
    success_url = reverse_lazy("fiscalyear_list")

    def get_queryset(self):
        return FiscalYear.objects.filter(is_closed=False)


@require_POST
@require(can_edit_books)
def fiscal_year_toggle_closed(request, pk):
    fiscal_year = get_object_or_404(FiscalYear, pk=pk)
    fiscal_year.is_closed = not fiscal_year.is_closed
    fiscal_year.save(update_fields=["is_closed"])
    if fiscal_year.is_closed:
        messages.success(request, f"Exercice {fiscal_year} clôturé.")
    else:
        messages.success(request, f"Exercice {fiscal_year} rouvert.")
    return redirect("fiscalyear_list")


# Recurring payments


class RecurringPaymentListView(BooksWriteMixin, ListView):
    template_name = "treasury/recurring_list.html"

    def get_queryset(self):
        return RecurringPayment.objects.select_related("account", "category")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        context["due_count"] = RecurringPayment.objects.filter(
            is_active=True, next_date__lte=today
        ).count()
        return context


class RecurringPaymentCreateView(BooksWriteMixin, FormPageMixin, CreateView):
    model = RecurringPayment
    form_class = RecurringPaymentForm
    title = "Nouveau paiement régulier"
    cancel_url = reverse_lazy("recurring_list")
    success_url = reverse_lazy("recurring_list")
    initial = {"start_date": timezone.localdate, "next_date": timezone.localdate}

    def form_valid(self, form):
        messages.success(self.request, "Paiement régulier créé.")
        return super().form_valid(form)


class RecurringPaymentUpdateView(BooksWriteMixin, FormPageMixin, UpdateView):
    model = RecurringPayment
    form_class = RecurringPaymentForm
    title = "Modifier le paiement régulier"
    cancel_url = reverse_lazy("recurring_list")
    success_url = reverse_lazy("recurring_list")

    def form_valid(self, form):
        messages.success(self.request, "Paiement régulier mis à jour.")
        return super().form_valid(form)


class RecurringPaymentDeleteView(BooksWriteMixin, FormPageMixin, DeleteView):
    model = RecurringPayment
    template_name = "confirm_delete.html"
    cancel_url = reverse_lazy("recurring_list")
    success_url = reverse_lazy("recurring_list")

    def form_valid(self, form):
        messages.success(self.request, "Paiement régulier supprimé.")
        return super().form_valid(form)


@require_POST
@require(can_edit_books)
def recurring_generate_due(request):
    created = generate_all_due()
    if created:
        messages.success(request, f"{len(created)} écriture(s) générée(s).")
    else:
        messages.success(request, "Aucune échéance due pour le moment.")
    return redirect("recurring_list")


@require_POST
@require(can_edit_books)
def recurring_generate_one(request, pk):
    payment = get_object_or_404(RecurringPayment, pk=pk)
    created = generate_occurrence(payment)
    if created:
        messages.success(
            request, f"{len(created)} écriture(s) générée(s) pour « {payment.label} »."
        )
    else:
        messages.success(request, f"Aucune échéance due pour « {payment.label} ».")
    return redirect("recurring_list")


@require_POST
@require(can_edit_books)
def recurring_toggle_active(request, pk):
    payment = get_object_or_404(RecurringPayment, pk=pk)
    payment.is_active = not payment.is_active
    payment.save(update_fields=["is_active"])
    state = "réactivé" if payment.is_active else "désactivé"
    messages.success(request, f"Paiement « {payment.label} » {state}.")
    return redirect("recurring_list")
