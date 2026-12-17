from django import forms

from .models import SecuritySettings


class SecuritySettingsForm(forms.ModelForm):
    class Meta:
        model = SecuritySettings
        fields = [
            "require_2fa",
            "max_failed_logins",
            "lockout_minutes",
            "session_idle_minutes",
            "audit_retention_days",
        ]
        widgets = {
            "require_2fa": forms.Select,
            "max_failed_logins": forms.NumberInput(attrs={"min": 0, "max": 50}),
            "lockout_minutes": forms.NumberInput(attrs={"min": 1, "max": 1440}),
            "session_idle_minutes": forms.NumberInput(attrs={"min": 0, "max": 10080}),
            "audit_retention_days": forms.NumberInput(attrs={"min": 0, "max": 3650}),
        }

    def clean_lockout_minutes(self):
        value = self.cleaned_data["lockout_minutes"]
        if value < 1:
            raise forms.ValidationError("Au moins 1 minute.")
        return value


class OTPTokenForm(forms.Form):
    token = forms.CharField(
        label="Code A2F",
        max_length=16,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "autofocus": True,
                "placeholder": "123456",
            }
        ),
    )

    def clean_token(self):
        return self.cleaned_data["token"].strip().replace(" ", "")


class ConfirmDisable2FAForm(forms.Form):
    password = forms.CharField(
        label="Mot de passe",
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    token = forms.CharField(
        label="Code A2F",
        max_length=16,
        required=False,
        help_text="Code de l'application ou code de secours.",
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code"}),
    )
