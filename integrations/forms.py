from django import forms

from treasury.models import Account, Category, Kind

from .models import Integration, StripeImportMode


class StripeSettingsForm(forms.ModelForm):
    api_key = forms.CharField(
        label="Clé secrète API",
        required=False,
        widget=forms.PasswordInput(
            render_value=False, attrs={"placeholder": "sk_live_… / sk_test_…"}
        ),
        help_text="Laissez vide pour conserver la clé déjà enregistrée.",
    )
    webhook_secret = forms.CharField(
        label="Secret du webhook",
        required=False,
        widget=forms.PasswordInput(render_value=False, attrs={"placeholder": "whsec_…"}),
        help_text="Laissez vide pour conserver le secret déjà enregistré.",
    )
    purge_invoices = forms.BooleanField(
        label="Supprimer les anciennes factures importées (éviter les doublons avec les payouts)",
        required=False,
        initial=True,
        help_text="Utile si vous passez en mode « virements uniquement » après avoir déjà sync des factures.",
    )

    class Meta:
        model = Integration
        fields = ["is_enabled", "import_mode", "account", "category", "label_prefix"]
        widgets = {
            "import_mode": forms.RadioSelect,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = Account.objects.filter(is_active=True)
        self.fields["category"].queryset = Category.objects.filter(kind=Kind.INCOME, is_active=True)
        if self.instance.api_key_hint:
            self.fields["api_key"].help_text = (
                f"Clé actuelle : {self.instance.api_key_hint}. " + self.fields["api_key"].help_text
            )
        if self.instance.webhook_secret:
            self.fields["webhook_secret"].help_text = (
                "Un secret est déjà enregistré. " + self.fields["webhook_secret"].help_text
            )
        # Only show purge when payouts-only (or switching to it) makes sense
        if self.instance.import_mode == StripeImportMode.INVOICES and not self.is_bound:
            self.fields["purge_invoices"].initial = False

    def save(self, commit=True):
        integration = super().save(commit=False)
        api_key = self.cleaned_data.get("api_key")
        webhook_secret = self.cleaned_data.get("webhook_secret")
        if api_key:
            integration.api_key = api_key
        if webhook_secret:
            integration.webhook_secret = webhook_secret
        if commit:
            integration.save()
        return integration
