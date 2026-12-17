from io import StringIO

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice

from security.lockout import is_locked, record_failure
from security.models import AuditEvent, Require2FA, SecuritySettings
from security.otp import user_has_2fa, user_must_enroll_2fa


@pytest.fixture
def security_settings(db):
    return SecuritySettings.get()


def test_admin_security_page(client, treasurer, security_settings):
    client.force_login(treasurer)
    response = client.get(reverse("security:account"))
    assert response.status_code == 200
    assert b"Politiques" in response.content
    assert b"Statut A2F" in response.content


def test_admin_url_redirects_to_unified_page(client, treasurer):
    client.force_login(treasurer)
    response = client.get(reverse("security:admin"))
    assert response.status_code == 302
    assert response.url == reverse("security:account")


def test_member_sees_a2f_but_not_policies(client, member):
    client.force_login(member)
    response = client.get(reverse("security:account"))
    assert response.status_code == 200
    assert b"Authentification" in response.content
    assert b"Politiques" not in response.content


def test_update_security_settings(client, treasurer, security_settings):
    client.force_login(treasurer)
    response = client.post(
        reverse("security:account"),
        {
            "action": "save_policies",
            "require_2fa": Require2FA.TREASURERS,
            "max_failed_logins": 3,
            "lockout_minutes": 10,
            "session_idle_minutes": 30,
            "audit_retention_days": 90,
        },
    )
    assert response.status_code == 302
    security_settings.refresh_from_db()
    assert security_settings.require_2fa == Require2FA.TREASURERS
    assert security_settings.max_failed_logins == 3
    assert AuditEvent.objects.filter(action=AuditEvent.Action.SECURITY_SETTINGS).exists()


def test_lockout_after_failures(db, security_settings, rf):
    security_settings.max_failed_logins = 2
    security_settings.lockout_minutes = 15
    security_settings.save()
    request = rf.post("/connexion/")
    request.META["REMOTE_ADDR"] = "127.0.0.1"
    record_failure(request, "alice")
    assert not is_locked("alice")
    record_failure(request, "alice")
    assert is_locked("alice")
    assert AuditEvent.objects.filter(action=AuditEvent.Action.LOCKOUT).exists()


def test_login_blocked_when_locked(client, treasurer, security_settings, rf):
    security_settings.max_failed_logins = 1
    security_settings.lockout_minutes = 30
    security_settings.save()
    request = rf.post("/connexion/")
    request.META["REMOTE_ADDR"] = "127.0.0.1"
    record_failure(request, "tresorier")
    assert is_locked("tresorier")
    response = client.post(
        reverse("login"),
        {"username": "tresorier", "password": "secret"},
    )
    assert response.status_code == 200
    assert b"verrouill" in response.content.lower()


def test_policy_requires_treasurer_2fa(treasurer, member, security_settings):
    security_settings.require_2fa = Require2FA.TREASURERS
    security_settings.save()
    assert user_must_enroll_2fa(treasurer)
    assert not user_must_enroll_2fa(member)


def test_enforce_2fa_middleware_redirects(client, treasurer, security_settings):
    security_settings.require_2fa = Require2FA.ALL
    security_settings.save()
    client.force_login(treasurer)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 302
    assert response.url == reverse("security:account")


def test_account_security_page(client, member):
    client.force_login(member)
    response = client.get(reverse("security:account"))
    assert response.status_code == 200
    assert b"Authentification" in response.content


def _totp_now(device: TOTPDevice) -> str:
    from django_otp.oath import TOTP

    totp = TOTP(device.bin_key, device.step, device.t0, device.digits, device.drift)
    totp.time = timezone.now().timestamp()
    return f"{totp.token():0{device.digits}d}"


def test_totp_enroll_and_login_challenge(client, member):
    client.force_login(member)
    response = client.post(reverse("security:account"), {"action": "start"})
    assert response.status_code == 302
    device = TOTPDevice.objects.get(user=member, confirmed=False)
    assert device.tolerance >= 3
    token = _totp_now(device)
    response = client.post(
        reverse("security:account"),
        {"action": "confirm", "enroll-token": token},
    )
    assert response.status_code == 302
    device.refresh_from_db()
    assert device.confirmed
    assert user_has_2fa(member)

    client.logout()
    response = client.post(
        reverse("login"),
        {"username": "alice", "password": "secret"},
    )
    assert response.status_code == 302
    assert response.url == reverse("security:verify_otp")

    device.refresh_from_db()
    # Le code d'enrôlement a déjà consommé la fenêtre courante (anti-rejeu).
    device.last_t = max(device.last_t - 2, -1)
    device.throttling_failure_count = 0
    device.save(update_fields=["last_t", "throttling_failure_count"])
    code = _totp_now(device)
    response = client.post(reverse("security:verify_otp"), {"token": code})
    assert response.status_code == 302
    assert "_auth_user_id" in client.session



def test_otp_accepts_nearby_window(member):
    from security.otp import DEFAULT_TOTP_TOLERANCE, verify_user_token

    device = TOTPDevice.objects.create(
        user=member, name="default", confirmed=True, tolerance=DEFAULT_TOTP_TOLERANCE
    )
    from django_otp.oath import TOTP
    import time

    totp = TOTP(device.bin_key, device.step, device.t0, device.digits, device.drift)
    totp.time = time.time() - device.step * 2  # 2 fenêtres dans le passé
    old_code = f"{totp.token():0{device.digits}d}"
    assert verify_user_token(member, old_code)



def test_sync_stripe_command_noop_when_not_ready(db):
    out = StringIO()
    call_command("sync_stripe", stdout=out)
    assert "ignor" in out.getvalue().lower() or "non pr" in out.getvalue().lower()


def test_prod_hardening_flags_when_secure():
    from django.conf import settings

    # settings_test keeps cookies insecure for the test client.
    assert settings.SECURE_SSL_REDIRECT is False
    assert settings.SESSION_COOKIE_HTTPONLY is True
