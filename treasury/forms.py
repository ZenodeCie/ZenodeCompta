from django import forms
from django.db.models import Q

from .models import (
    RECEIPT_VALIDATORS,
    Account,
    Category,
    FiscalYear,
    Kind,
    Receipt,
    RecurringPayment,
    Transaction,
    Transfer,
)


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%d")


def active_or_current(model, current_id):
    return model.objects.filter(Q(is_active=True) | Q(pk=current_id))


class ReceiptField(forms.FileField):
    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("label", "Justificatif")
        kwargs.setdefault("help_text", "PDF ou image, 10 Mo maximum.")
        super().__init__(validators=RECEIPT_VALIDATORS, **kwargs)


class AccountForm(forms.ModelForm):
    class Meta:
        model = Account
        fields = ["name", "type", "iban", "opening_balance", "opening_date", "is_active"]
        widgets = {"opening_date": DateInput()}


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name", "kind", "is_active"]


class FiscalYearForm(forms.ModelForm):
    class Meta:
        model = FiscalYear
        fields = ["label", "start_date", "end_date"]
        widgets = {"start_date": DateInput(), "end_date": DateInput()}


class TransactionForm(forms.ModelForm):
    receipt = ReceiptField()

    class Meta:
        model = Transaction
        fields = [
            "date",
            "account",
            "kind",
            "category",
            "amount",
            "label",
            "payee",
            "payment_method",
            "reference",
            "notes",
        ]
        widgets = {"date": DateInput(), "notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = active_or_current(Account, self.instance.account_id)
        self.fields["category"].queryset = active_or_current(Category, self.instance.category_id)
        self.fields["category"].label_from_instance = lambda category: (
            f"{category.get_kind_display()} · {category.name}"
        )
        if self.instance.pk:
            del self.fields["receipt"]

    def save(self, commit=True):
        transaction = super().save(commit)
        file = self.cleaned_data.get("receipt")
        if commit and file:
            Receipt.objects.create(transaction=transaction, file=file, original_name=file.name)
        return transaction


class ReceiptForm(forms.Form):
    file = ReceiptField(required=True, label="Fichier")


class TransferForm(forms.ModelForm):
    class Meta:
        model = Transfer
        fields = ["date", "from_account", "to_account", "amount", "label", "reference"]
        widgets = {"date": DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["from_account"].queryset = active_or_current(
            Account, self.instance.from_account_id
        )
        self.fields["to_account"].queryset = active_or_current(Account, self.instance.to_account_id)


class RecurringPaymentForm(forms.ModelForm):
    class Meta:
        model = RecurringPayment
        fields = [
            "label",
            "kind",
            "account",
            "category",
            "amount",
            "payee",
            "payment_method",
            "frequency",
            "start_date",
            "next_date",
            "end_date",
            "is_active",
            "notes",
        ]
        widgets = {
            "start_date": DateInput(),
            "next_date": DateInput(),
            "end_date": DateInput(),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = active_or_current(Account, self.instance.account_id)
        self.fields["category"].queryset = active_or_current(Category, self.instance.category_id)
        self.fields["category"].label_from_instance = lambda category: (
            f"{category.get_kind_display()} · {category.name}"
        )
        if not self.instance.pk:
            self.fields["next_date"].required = False
            self.fields["next_date"].help_text = "Par défaut = première échéance."

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("next_date") and cleaned.get("start_date"):
            cleaned["next_date"] = cleaned["start_date"]
        return cleaned


class TransactionFilterForm(forms.Form):
    RECONCILED_CHOICES = [("", "Pointage"), ("yes", "Pointées"), ("no", "Non pointées")]

    q = forms.CharField(required=False, label="Recherche")
    fiscal_year = forms.ModelChoiceField(
        FiscalYear.objects.all(), required=False, empty_label="Tous exercices", label="Exercice"
    )
    account = forms.ModelChoiceField(
        Account.objects.all(), required=False, empty_label="Tous comptes", label="Compte"
    )
    kind = forms.ChoiceField(
        choices=[("", "Recettes et dépenses"), *Kind.choices], required=False, label="Sens"
    )
    category = forms.ModelChoiceField(
        Category.objects.all(), required=False, empty_label="Toutes catégories", label="Catégorie"
    )
    reconciled = forms.ChoiceField(choices=RECONCILED_CHOICES, required=False, label="Pointage")
    date_from = forms.DateField(required=False, label="Du", widget=DateInput())
    date_to = forms.DateField(required=False, label="Au", widget=DateInput())

    def filter(self, queryset):
        if not self.is_valid():
            return queryset
        data = self.cleaned_data
        if data["q"]:
            queryset = queryset.filter(
                Q(label__icontains=data["q"])
                | Q(payee__icontains=data["q"])
                | Q(reference__icontains=data["q"])
            )
        if data["fiscal_year"]:
            queryset = queryset.filter(
                date__range=(data["fiscal_year"].start_date, data["fiscal_year"].end_date)
            )
        if data["account"]:
            queryset = queryset.filter(account=data["account"])
        if data["kind"]:
            queryset = queryset.filter(kind=data["kind"])
        if data["category"]:
            queryset = queryset.filter(category=data["category"])
        if data["reconciled"]:
            queryset = queryset.filter(reconciled=data["reconciled"] == "yes")
        if data["date_from"]:
            queryset = queryset.filter(date__gte=data["date_from"])
        if data["date_to"]:
            queryset = queryset.filter(date__lte=data["date_to"])
        return queryset
