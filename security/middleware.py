from django.contrib.auth import logout
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone

from .models import SecuritySettings
from .otp import user_must_enroll_2fa

SESSION_LAST_SEEN = "security_last_seen"
PARTIAL_AUTH_USER = "security_partial_auth_user"
PARTIAL_AUTH_BACKEND = "security_partial_auth_backend"


class SessionIdleMiddleware:
    """Expire la session après une période d'inactivité configurable."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            settings_obj = SecuritySettings.get()
            idle = settings_obj.session_idle_minutes
            if idle:
                now = timezone.now().timestamp()
                last = request.session.get(SESSION_LAST_SEEN)
                if last and (now - float(last)) > idle * 60:
                    logout(request)
                    request.session.flush()
                    return redirect(f"{reverse('login')}?idle=1")
                request.session[SESSION_LAST_SEEN] = now
        return self.get_response(request)


class Enforce2FAMiddleware:
    """Force l'enrôlement A2F quand la politique l'exige."""

    ALLOWED_PREFIXES = (
        "/securite/",
        "/connexion/",
        "/deconnexion/",
        "/mot-de-passe/",
        "/static/",
        "/integrations/stripe/webhook/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and user_must_enroll_2fa(request.user):
            path = request.path
            if not any(path.startswith(prefix) for prefix in self.ALLOWED_PREFIXES):
                return redirect("security:account")
        return self.get_response(request)
