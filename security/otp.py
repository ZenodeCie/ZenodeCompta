from __future__ import annotations

import base64
import io

from django.utils import timezone
from django_otp import devices_for_user
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from treasury.roles import TREASURER, has_role

from .models import Require2FA, SecuritySettings

# ±3 fenêtres de 30s → tolère ~90s de décalage d'horloge téléphone/serveur.
DEFAULT_TOTP_TOLERANCE = 3


def normalize_otp_token(token: str | None) -> str:
    raw = (token or "").strip().replace(" ", "").replace("-", "")
    return "".join(ch for ch in raw if ch.isalnum())


def confirmed_totp_devices(user):
    return [
        d
        for d in devices_for_user(user, confirmed=True)
        if isinstance(d, TOTPDevice)
    ]


def user_has_2fa(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return any(confirmed_totp_devices(user))


def policy_requires_2fa(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    policy = SecuritySettings.get().require_2fa
    if policy == Require2FA.ALL:
        return True
    if policy == Require2FA.TREASURERS:
        return has_role(user, TREASURER)
    return False


def user_must_enroll_2fa(user) -> bool:
    return policy_requires_2fa(user) and not user_has_2fa(user)


def ensure_totp_tolerance(device: TOTPDevice) -> None:
    if device.tolerance < DEFAULT_TOTP_TOLERANCE:
        device.tolerance = DEFAULT_TOTP_TOLERANCE
        device.save(update_fields=["tolerance"])


def get_or_create_pending_totp(user) -> TOTPDevice:
    pending = TOTPDevice.objects.filter(user=user, confirmed=False, name="default").first()
    if pending:
        ensure_totp_tolerance(pending)
        return pending
    # Remplace les brouillons précédents.
    TOTPDevice.objects.filter(user=user, confirmed=False).delete()
    return TOTPDevice.objects.create(
        user=user,
        name="default",
        confirmed=False,
        tolerance=DEFAULT_TOTP_TOLERANCE,
    )


def confirm_totp(device: TOTPDevice, token: str) -> bool:
    ensure_totp_tolerance(device)
    return device.verify_token(normalize_otp_token(token))


def disable_2fa(user):
    for device in devices_for_user(user):
        device.delete()


def regenerate_static_tokens(user, count: int = 8) -> list[str]:
    StaticDevice.objects.filter(user=user).delete()
    device = StaticDevice.objects.create(user=user, name="backup", confirmed=True)
    tokens = []
    for _ in range(count):
        token = StaticToken.random_token()
        StaticToken.objects.create(device=device, token=token)
        tokens.append(token)
    return tokens


def otp_retry_message(user) -> str | None:
    """Message si un appareil A2F est encore en période de throttling."""
    soonest = None
    for device in devices_for_user(user, confirmed=True):
        allowed, info = device.verify_is_allowed()
        if allowed or not info:
            continue
        until = info.get("locked_until")
        if until is not None and (soonest is None or until < soonest):
            soonest = until
    if soonest is None:
        return None
    wait = max(1, int((soonest - timezone.now()).total_seconds()))
    return f"Trop de tentatives. Réessayez dans {wait} s."


def reset_otp_throttles(user) -> None:
    for device in devices_for_user(user, confirmed=True):
        device.throttle_reset(commit=True)
        if isinstance(device, TOTPDevice):
            ensure_totp_tolerance(device)


def verify_user_token(user, token: str) -> bool:
    token = normalize_otp_token(token)
    if not token:
        return False

    devices = list(devices_for_user(user, confirmed=True))
    # Codes à 6 chiffres → TOTP uniquement (évite de throttler les codes de secours).
    # Sinon → codes de secours (static) en priorité.
    if token.isdigit():
        candidates = [d for d in devices if isinstance(d, TOTPDevice)]
    else:
        candidates = [d for d in devices if isinstance(d, StaticDevice)]

    for device in candidates:
        if isinstance(device, TOTPDevice):
            ensure_totp_tolerance(device)
        if device.verify_token(token):
            return True
    return False


def totp_qr_data_uri(device: TOTPDevice, issuer: str = "Zenode Compta") -> str:
    import qrcode
    from urllib.parse import quote

    ensure_totp_tolerance(device)
    label = f"{issuer}:{device.user.get_username()}"
    uri = device.config_url
    # django-otp builds otpauth:// with username; ensure issuer is present.
    if "issuer=" not in uri:
        uri = f"{uri}&issuer={quote(issuer)}" if "?" in uri else f"{uri}?issuer={quote(issuer)}"
    img = qrcode.make(uri)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}", uri, label
