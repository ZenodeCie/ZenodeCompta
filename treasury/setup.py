from datetime import date
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.models import Group, User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from .backup import BackupError, import_zip_bytes
from .backup_views import BackupImportForm, _read_upload, pick_login_user
from .forms import DateInput
from .models import Account, Category, FiscalYear, Kind, Organization
from .roles import TREASURER

STARTER_CATEGORIES = {
    Kind.INCOME: [
        "Cotisations",
        "Dons",
        "Subventions",
        "Ventes et prestations",
        "Autres recettes",
    ],
    Kind.EXPENSE: [
        "Achats et fournitures",
        "Locations",
        "Assurances",
        "Frais bancaires",
        "Déplacements et missions",
        "Communication",
        "Autres dépenses",
    ],
}


class SetupForm(forms.Form):
    organization_name = forms.CharField(
        label="Nom de l'association",
        max_length=200,
        widget=forms.TextInput(attrs={"autocomplete": "organization"}),
    )

    username = forms.CharField(
        label="Identifiant administrateur",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "username"}),
    )
    first_name = forms.CharField(label="Prénom", max_length=150, required=False)
    last_name = forms.CharField(label="Nom", max_length=150, required=False)
    password1 = forms.CharField(
        label="Mot de passe",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirmation du mot de passe",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    fiscal_label = forms.CharField(label="Libellé de l'exercice", max_length=50)
    fiscal_start = forms.DateField(label="Début de l'exercice", widget=DateInput())
    fiscal_end = forms.DateField(label="Fin de l'exercice", widget=DateInput())

    account_name = forms.CharField(label="Nom du compte principal", max_length=100)
    account_type = forms.ChoiceField(
        label="Type de compte",
        choices=Account.Type.choices,
        initial=Account.Type.BANK,
    )
    account_iban = forms.CharField(label="IBAN", max_length=34, required=False)
    opening_balance = forms.DecimalField(
        label="Solde initial",
        max_digits=12,
        decimal_places=2,
        initial=Decimal("0.00"),
        min_value=Decimal("0.00"),
    )
    opening_date = forms.DateField(label="Date d'ouverture du compte", widget=DateInput())

    seed_categories = forms.BooleanField(
        label="Créer les catégories usuelles (cotisations, dons, achats…)",
        required=False,
        initial=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        year = date.today().year
        self.fields["fiscal_label"].initial = str(year)
        self.fields["fiscal_start"].initial = date(year, 1, 1)
        self.fields["fiscal_end"].initial = date(year, 12, 31)
        self.fields["opening_date"].initial = date(year, 1, 1)
        self.fields["account_name"].initial = "Compte bancaire"

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("Cet identifiant est déjà pris.")
        return username

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 != p2:
            self.add_error("password2", "Les mots de passe ne correspondent pas.")
        elif p1:
            user = User(
                username=cleaned.get("username") or "",
                first_name=cleaned.get("first_name") or "",
                last_name=cleaned.get("last_name") or "",
            )
            try:
                validate_password(p1, user=user)
            except ValidationError as exc:
                self.add_error("password1", exc)
        start, end = cleaned.get("fiscal_start"), cleaned.get("fiscal_end")
        if start and end and end <= start:
            self.add_error("fiscal_end", "La date de fin doit être postérieure au début.")
        return cleaned


def ensure_role_groups():
    for name in ("treasurer", "member", "viewer"):
        Group.objects.get_or_create(name=name)


@transaction.atomic
def apply_setup(form: SetupForm) -> User:
    data = form.cleaned_data
    ensure_role_groups()

    user = User.objects.create_user(
        username=data["username"],
        password=data["password1"],
        first_name=data.get("first_name") or "",
        last_name=data.get("last_name") or "",
        is_staff=True,
        is_superuser=True,
    )
    user.groups.add(Group.objects.get(name=TREASURER))

    FiscalYear.objects.create(
        label=data["fiscal_label"],
        start_date=data["fiscal_start"],
        end_date=data["fiscal_end"],
    )

    Account.objects.create(
        name=data["account_name"],
        type=data["account_type"],
        iban=data.get("account_iban") or "",
        opening_balance=data["opening_balance"],
        opening_date=data["opening_date"],
    )

    if data.get("seed_categories"):
        for kind, names in STARTER_CATEGORIES.items():
            for name in names:
                Category.objects.get_or_create(name=name, kind=kind)

    org = Organization.get()
    org.name = data["organization_name"]
    org.is_configured = True
    org.configured_at = timezone.now()
    org.save()
    return user


class SetupView(View):
    template_name = "setup/wizard.html"

    def dispatch(self, request, *args, **kwargs):
        if Organization.configured():
            return redirect("dashboard")
        return super().dispatch(request, *args, **kwargs)

    def _context(self, form=None, import_form=None):
        return {
            "form": form or SetupForm(),
            "import_form": import_form or BackupImportForm(),
            "title": "Configuration initiale",
        }

    def get(self, request):
        return render(request, self.template_name, self._context())

    def post(self, request):
        if request.POST.get("action") == "import":
            import_form = BackupImportForm(request.POST, request.FILES)
            if not import_form.is_valid():
                return render(
                    request,
                    self.template_name,
                    self._context(import_form=import_form),
                    status=400,
                )
            try:
                import_zip_bytes(_read_upload(import_form.cleaned_data["archive"]))
            except BackupError as error:
                import_form.add_error("archive", str(error))
                return render(
                    request,
                    self.template_name,
                    self._context(import_form=import_form),
                    status=400,
                )
            except Exception:
                import_form.add_error(
                    "archive",
                    "Impossible d'importer cette sauvegarde. Vérifiez le fichier.",
                )
                return render(
                    request,
                    self.template_name,
                    self._context(import_form=import_form),
                    status=400,
                )
            user = pick_login_user()
            if not user:
                messages.error(
                    request,
                    "Sauvegarde importée, mais aucun utilisateur actif n'a été trouvé.",
                )
                return redirect("login")
            login(request, user)
            messages.success(request, "Configuration restaurée depuis la sauvegarde.")
            return redirect("dashboard")

        form = SetupForm(request.POST)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                self._context(form=form),
                status=400,
            )
        user = apply_setup(form)
        login(request, user)
        return redirect("dashboard")


class SetupRequiredMiddleware:
    """Redirects every page to the setup wizard until the instance is configured."""

    EXEMPT_PREFIXES = (
        "/configuration",
        "/static/",
        "/favicon.ico",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        configured = Organization.configured()
        if not configured and not any(path.startswith(p) for p in self.EXEMPT_PREFIXES):
            return redirect(reverse("setup"))
        if configured and path.startswith("/configuration"):
            return redirect(reverse("dashboard"))
        return self.get_response(request)
