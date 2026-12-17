from django import forms
from django.contrib import messages
from django.contrib.auth.models import Group, User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from security.audit import log_event
from security.models import AuditEvent

from .models import Organization
from .roles import MEMBER, TREASURER, VIEWER, can_edit_books, require
from .setup import ensure_role_groups

ROLE_CHOICES = [
    (TREASURER, "Trésorier — gestion complète"),
    (MEMBER, "Membre — notes de frais"),
    (VIEWER, "Lecteur — consultation seule"),
]

ROLE_LABELS = {
    TREASURER: "Trésorier",
    MEMBER: "Membre",
    VIEWER: "Lecteur",
}


def user_role(user):
    roles = set(user.groups.values_list("name", flat=True))
    for role in (TREASURER, MEMBER, VIEWER):
        if role in roles:
            return role
    return ""


def set_user_role(user, role):
    ensure_role_groups()
    role_names = [TREASURER, MEMBER, VIEWER]
    user.groups.remove(*user.groups.filter(name__in=role_names))
    user.groups.add(Group.objects.get(name=role))
    # Staff reserved to treasurers (accès technique éventuel).
    user.is_staff = role == TREASURER or user.is_superuser
    user.save(update_fields=["is_staff"])

class OrganizationForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ["name"]
        labels = {"name": "Nom de l'association"}


class UserForm(forms.Form):
    username = forms.CharField(label="Identifiant", max_length=150)
    first_name = forms.CharField(label="Prénom", max_length=150, required=False)
    last_name = forms.CharField(label="Nom", max_length=150, required=False)
    email = forms.EmailField(label="E-mail", required=False)
    role = forms.ChoiceField(label="Rôle", choices=ROLE_CHOICES)
    is_active = forms.BooleanField(label="Compte actif", required=False, initial=True)
    password1 = forms.CharField(
        label="Mot de passe",
        widget=forms.PasswordInput,
        required=False,
        help_text="Laisser vide pour ne pas changer (modification).",
    )
    password2 = forms.CharField(
        label="Confirmation",
        widget=forms.PasswordInput,
        required=False,
    )

    def __init__(self, *args, user=None, creating=False, **kwargs):
        self.instance = user
        self.creating = creating
        super().__init__(*args, **kwargs)
        if creating:
            self.fields["password1"].required = True
            self.fields["password2"].required = True
            self.fields["password1"].help_text = ""
        if user:
            self.fields["username"].initial = user.username
            self.fields["first_name"].initial = user.first_name
            self.fields["last_name"].initial = user.last_name
            self.fields["email"].initial = user.email
            self.fields["role"].initial = user_role(user) or MEMBER
            self.fields["is_active"].initial = user.is_active

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        qs = User.objects.filter(username__iexact=username)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("Cet identifiant est déjà utilisé.")
        return username

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if self.creating or p1 or p2:
            if not p1:
                self.add_error("password1", "Mot de passe requis.")
            elif p1 != p2:
                self.add_error("password2", "Les mots de passe ne correspondent pas.")
            elif p1:
                user = self.instance or User(
                    username=cleaned.get("username") or "",
                    first_name=cleaned.get("first_name") or "",
                    last_name=cleaned.get("last_name") or "",
                    email=cleaned.get("email") or "",
                )
                try:
                    validate_password(p1, user=user)
                except ValidationError as exc:
                    self.add_error("password1", exc)
        return cleaned


@require(can_edit_books)
def admin_home(request):
    org = Organization.get()
    users = User.objects.order_by("username")
    return render(
        request,
        "administration/home.html",
        {
            "organization": org,
            "user_count": users.count(),
            "active_count": users.filter(is_active=True).count(),
        },
    )


@require(can_edit_books)
def admin_accounts(request):
    """Liste des comptes dans le shell Paramètres (la nav principale garde /comptes/)."""
    from .views import AccountListView

    return AccountListView.as_view()(request)


@require(can_edit_books)
def admin_recurring(request):
    """Paiements réguliers dans le shell Paramètres."""
    from .views import RecurringPaymentListView

    return RecurringPaymentListView.as_view()(request)


@require(can_edit_books)
def organization_edit(request):
    org = Organization.get()
    form = OrganizationForm(request.POST or None, instance=org)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Association mise à jour.")
        return redirect("admin_home")
    return render(
        request,
        "administration/organization_form.html",
        {"form": form, "title": "Association"},
    )


@require(can_edit_books)
def user_list(request):
    users = []
    for user in User.objects.order_by("username"):
        role = user_role(user)
        users.append(
            {
                "user": user,
                "role": role,
                "role_label": ROLE_LABELS.get(role, "—"),
            }
        )
    return render(request, "administration/user_list.html", {"users": users})


@require(can_edit_books)
def user_create(request):
    form = UserForm(request.POST or None, creating=True)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        with transaction.atomic():
            user = User.objects.create_user(
                username=data["username"],
                password=data["password1"],
                first_name=data.get("first_name") or "",
                last_name=data.get("last_name") or "",
                email=data.get("email") or "",
                is_active=data.get("is_active", True),
            )
            set_user_role(user, data["role"])
        log_event(
            request,
            action=AuditEvent.Action.USER_CREATE,
            target=user.username,
            detail=f"role={data['role']}",
        )
        messages.success(request, f"Utilisateur « {user.username} » créé.")
        return redirect("admin_user_list")
    return render(
        request,
        "administration/user_form.html",
        {"form": form, "title": "Nouvel utilisateur", "creating": True},
    )


@require(can_edit_books)
def user_edit(request, pk):
    user = get_object_or_404(User, pk=pk)
    form = UserForm(request.POST or None, user=user, creating=False)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if user.pk == request.user.pk and data["role"] != TREASURER:
            messages.error(request, "Vous ne pouvez pas retirer votre propre rôle de trésorier.")
            return redirect("admin_user_edit", pk=pk)
        if user.pk == request.user.pk and not data.get("is_active", True):
            messages.error(request, "Vous ne pouvez pas désactiver votre propre compte.")
            return redirect("admin_user_edit", pk=pk)

        with transaction.atomic():
            user.username = data["username"]
            user.first_name = data.get("first_name") or ""
            user.last_name = data.get("last_name") or ""
            user.email = data.get("email") or ""
            user.is_active = bool(data.get("is_active"))
            if data.get("password1"):
                user.set_password(data["password1"])
            user.save()
            set_user_role(user, data["role"])
        log_event(
            request,
            action=AuditEvent.Action.USER_UPDATE,
            target=user.username,
            detail=f"role={data['role']}",
        )
        messages.success(request, "Utilisateur enregistré.")
        return redirect("admin_user_list")

    return render(
        request,
        "administration/user_form.html",
        {
            "form": form,
            "title": f"Modifier {user.get_username()}",
            "creating": False,
            "edited_user": user,
        },
    )


@require_POST
@require(can_edit_books)
def user_toggle_active(request, pk):
    user = get_object_or_404(User, pk=pk)
    if user.pk == request.user.pk:
        messages.error(request, "Vous ne pouvez pas désactiver votre propre compte.")
        return redirect("admin_user_list")
    user.is_active = not user.is_active
    user.save(update_fields=["is_active"])
    state = "réactivé" if user.is_active else "désactivé"
    log_event(
        request,
        action=AuditEvent.Action.USER_TOGGLE,
        target=user.username,
        detail=state,
    )
    messages.success(request, f"Compte « {user.username} » {state}.")
    return redirect("admin_user_list")
