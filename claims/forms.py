from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone

from treasury.forms import DateInput, ReceiptField
from treasury.models import Account, Category, Kind, PaymentMethod, Receipt

from .models import ClaimLine, ExpenseClaim


class ClaimForm(forms.ModelForm):
    class Meta:
        model = ExpenseClaim
        fields = ["title", "requester", "requester_name", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, on_behalf=False, **kwargs):
        super().__init__(*args, **kwargs)
        if on_behalf:
            self.fields["requester"].queryset = get_user_model().objects.filter(is_active=True)
        else:
            del self.fields["requester"]
            del self.fields["requester_name"]


class ClaimLineForm(forms.ModelForm):
    receipt_file = ReceiptField()

    class Meta:
        model = ClaimLine
        fields = ["date", "description", "category", "amount"]
        widgets = {"date": DateInput()}

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("initial", {"date": timezone.localdate()})
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(
            kind=Kind.EXPENSE, is_active=True
        )

    def save(self, commit=True):
        line = super().save(commit=False)
        file = self.cleaned_data.get("receipt_file")
        if file:
            line.receipt = Receipt.objects.create(file=file, original_name=file.name)
        if commit:
            line.save()
        return line


class PaymentForm(forms.Form):
    account = forms.ModelChoiceField(
        Account.objects.filter(is_active=True), label="Compte de paiement"
    )
    date = forms.DateField(label="Date du remboursement", widget=DateInput())
    payment_method = forms.ChoiceField(
        choices=PaymentMethod.choices, initial=PaymentMethod.TRANSFER, label="Moyen de paiement"
    )
    amount = forms.DecimalField(
        label="Montant à rembourser",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        help_text="Vous pouvez rembourser seulement une partie ; le reste restera dû.",
    )

    def __init__(self, *args, remaining=None, **kwargs):
        kwargs.setdefault("initial", {"date": timezone.localdate()})
        if remaining is not None:
            kwargs["initial"]["amount"] = remaining
        super().__init__(*args, **kwargs)
        if remaining is not None:
            remaining = Decimal(str(remaining)).quantize(Decimal("0.01"))
            self.fields["amount"].initial = remaining
        self.remaining = remaining
        if remaining is not None:
            self.fields["amount"].help_text = (
                f"Reste à rembourser : {remaining} €. "
                "Indiquez un montant inférieur pour un remboursement partiel."
            )

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if self.remaining is not None and amount > self.remaining:
            raise forms.ValidationError(
                f"Le montant dépasse le reste à rembourser ({self.remaining} €)."
            )
        return amount


class WaiveForm(forms.Form):
    date = forms.DateField(label="Date de l'abandon", widget=DateInput())

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("initial", {"date": timezone.localdate()})
        super().__init__(*args, **kwargs)
