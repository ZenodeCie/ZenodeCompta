from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from treasury.roles import can_edit_books, require

from .audit import log_event
from .forms import ConfirmDisable2FAForm, OTPTokenForm, SecuritySettingsForm
from .lockout import clear_failures, is_locked, locked_until, record_failure
from .middleware import PARTIAL_AUTH_BACKEND, PARTIAL_AUTH_USER
from .models import AuditEvent, Require2FA, SecuritySettings
from .otp import (
    confirm_totp,
    disable_2fa,
    get_or_create_pending_totp,
    otp_retry_message,
    policy_requires_2fa,
    regenerate_static_tokens,
    reset_otp_throttles,
    totp_qr_data_uri,
    user_has_2fa,
    verify_user_token,
)

User = get_user_model()


def _safe_next(request, candidate: str | None) -> str:
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return reverse("dashboard")


class ZenodeLoginView(LoginView):
    template_name = "registration/login.html"
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if self.request.GET.get("idle"):
            ctx["idle_message"] = "Session expirée pour inactivité. Reconnectez-vous."
        return ctx

    def form_valid(self, form):
        username = form.cleaned_data.get("username")
        if is_locked(username):
            until = locked_until(username)
            when = timezone.localtime(until).strftime("%H:%M") if until else ""
            form.add_error(
                None,
                f"Compte temporairement verrouillé{f' jusqu’à {when}' if when else ''}.",
            )
            self._skip_failure_count = True
            return self.form_invalid(form)

        auth_user = form.get_user()
        clear_failures(username)

        if user_has_2fa(auth_user):
            self.request.session[PARTIAL_AUTH_USER] = auth_user.pk
            self.request.session[PARTIAL_AUTH_BACKEND] = getattr(
                auth_user, "backend", "django.contrib.auth.backends.ModelBackend"
            )
            self.request.session["security_login_next"] = self.get_redirect_url()
            self.request.session.save()
            return redirect("security:verify_otp")

        login(self.request, auth_user)
        log_event(
            self.request,
            action=AuditEvent.Action.LOGIN_SUCCESS,
            actor=auth_user,
            target=auth_user.get_username(),
        )
        return redirect(_safe_next(self.request, self.get_redirect_url()))

    def form_invalid(self, form):
        if not getattr(self, "_skip_failure_count", False):
            username = form.data.get("username", "")
            if username and not is_locked(username):
                record_failure(self.request, username)
        return super().form_invalid(form)


@require_http_methods(["GET", "POST"])
def verify_otp(request):
    user_id = request.session.get(PARTIAL_AUTH_USER)
    if not user_id:
        return redirect("login")
    try:
        user = User.objects.get(pk=user_id, is_active=True)
    except User.DoesNotExist:
        request.session.pop(PARTIAL_AUTH_USER, None)
        return redirect("login")

    form = OTPTokenForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if is_locked(user.get_username()):
            messages.error(request, "Compte temporairement verrouillé.")
            return redirect("login")
        retry_msg = otp_retry_message(user)
        if retry_msg:
            form.add_error("token", retry_msg)
        elif verify_user_token(user, form.cleaned_data["token"]):
            backend = request.session.get(PARTIAL_AUTH_BACKEND) or (
                "django.contrib.auth.backends.ModelBackend"
            )
            next_url = request.session.pop("security_login_next", None)
            request.session.pop(PARTIAL_AUTH_USER, None)
            request.session.pop(PARTIAL_AUTH_BACKEND, None)
            clear_failures(user.get_username())
            reset_otp_throttles(user)
            login(request, user, backend=backend)
            log_event(
                request,
                action=AuditEvent.Action.LOGIN_SUCCESS,
                actor=user,
                target=user.get_username(),
                detail="A2F",
            )
            return redirect(_safe_next(request, next_url))
        else:
            record_failure(request, user.get_username())
            form.add_error(
                "token",
                "Code invalide. Vérifiez l’heure du téléphone, ou utilisez un code de secours.",
            )

    return render(
        request,
        "security/verify_otp.html",
        {"form": form, "username": user.get_username()},
    )


@login_required
@require_http_methods(["GET", "POST"])
def account_security(request):
    """Page Sécurité unifiée : A2F perso + politiques/audit (trésoriers)."""
    settings_obj = SecuritySettings.get()
    is_admin = can_edit_books(request.user)
    has_2fa = user_has_2fa(request.user)
    required = policy_requires_2fa(request.user)
    pending = None
    qr_data = None
    config_url = None
    backup_codes = request.session.pop("security_backup_codes", None)

    enroll_form = OTPTokenForm(prefix="enroll")
    disable_form = ConfirmDisable2FAForm(prefix="disable")
    settings_form = (
        SecuritySettingsForm(instance=settings_obj) if is_admin else None
    )

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "save_policies" and is_admin:
            settings_form = SecuritySettingsForm(request.POST, instance=settings_obj)
            if settings_form.is_valid():
                settings_form.save()
                log_event(
                    request,
                    action=AuditEvent.Action.SECURITY_SETTINGS,
                    detail=f"require_2fa={settings_form.cleaned_data['require_2fa']}",
                )
                messages.success(request, "Paramètres de sécurité enregistrés.")
                return redirect("security:account")

        elif action == "start" and not has_2fa:
            get_or_create_pending_totp(request.user)
            messages.info(request, "Scannez le QR code puis validez avec un code.")
            return redirect("security:account")

        elif action == "confirm" and not has_2fa:
            pending = get_or_create_pending_totp(request.user)
            enroll_form = OTPTokenForm(request.POST, prefix="enroll")
            if enroll_form.is_valid():
                if confirm_totp(pending, enroll_form.cleaned_data["token"]):
                    pending.confirmed = True
                    pending.save(update_fields=["confirmed"])
                    codes = regenerate_static_tokens(request.user)
                    request.session["security_backup_codes"] = codes
                    log_event(
                        request,
                        action=AuditEvent.Action.TOTP_ENROLL,
                        target=request.user.get_username(),
                    )
                    messages.success(
                        request,
                        "A2F activée. Conservez vos codes de secours en lieu sûr.",
                    )
                    return redirect("security:account")
                enroll_form.add_error("token", "Code invalide.")

        elif action == "disable" and has_2fa:
            if required:
                messages.error(
                    request,
                    "La politique de l'instance impose l'A2F : désactivation impossible.",
                )
                return redirect("security:account")
            disable_form = ConfirmDisable2FAForm(request.POST, prefix="disable")
            if disable_form.is_valid():
                data = disable_form.cleaned_data
                if not request.user.check_password(data["password"]):
                    disable_form.add_error("password", "Mot de passe incorrect.")
                elif not verify_user_token(request.user, data["token"]):
                    disable_form.add_error("token", "Code A2F invalide.")
                else:
                    disable_2fa(request.user)
                    log_event(
                        request,
                        action=AuditEvent.Action.TOTP_DISABLE,
                        target=request.user.get_username(),
                    )
                    messages.success(request, "A2F désactivée.")
                    return redirect("security:account")

        elif action == "cancel" and not has_2fa:
            from django_otp.plugins.otp_totp.models import TOTPDevice

            TOTPDevice.objects.filter(user=request.user, confirmed=False).delete()
            messages.info(request, "Activation A2F annulée.")
            return redirect("security:account")

    if not has_2fa:
        from django_otp.plugins.otp_totp.models import TOTPDevice

        pending = TOTPDevice.objects.filter(
            user=request.user, confirmed=False, name="default"
        ).first()
        if pending:
            org_name = "Zenode Compta"
            try:
                from treasury.models import Organization

                org = Organization.get()
                if org.name:
                    org_name = org.name
            except Exception:
                pass
            qr_data, config_url, _ = totp_qr_data_uri(pending, issuer=org_name)

    users = []
    recent_events = []
    if is_admin:
        for user in User.objects.order_by("username"):
            users.append(
                {
                    "user": user,
                    "has_2fa": user_has_2fa(user),
                    "required": policy_requires_2fa(user),
                }
            )
        recent_events = list(AuditEvent.objects.select_related("actor")[:8])

    policy_label = dict(Require2FA.choices).get(settings_obj.require_2fa, "")
    return render(
        request,
        "security/account.html",
        {
            "has_2fa": has_2fa,
            "required": required,
            "policy_label": policy_label,
            "pending": pending,
            "qr_data": qr_data,
            "config_url": config_url,
            "enroll_form": enroll_form,
            "disable_form": disable_form,
            "backup_codes": backup_codes,
            "is_admin": is_admin,
            "settings_form": settings_form,
            "users": users,
            "recent_events": recent_events,
        },
    )


@require(can_edit_books)
def admin_security(request):
    """Ancienne URL admin → page Sécurité unifiée."""
    return redirect("security:account")


@require(can_edit_books)
def admin_audit(request):
    action = request.GET.get("action") or ""
    qs = AuditEvent.objects.select_related("actor")
    if action:
        qs = qs.filter(action=action)
    return render(
        request,
        "security/audit.html",
        {
            "events": qs[:200],
            "actions": AuditEvent.Action.choices,
            "current_action": action,
        },
    )


@require_POST
@login_required
def logout_and_audit(request):
    log_event(
        request,
        action=AuditEvent.Action.LOGOUT,
        actor=request.user,
        target=request.user.get_username(),
    )
    logout(request)
    return redirect("login")
