from __future__ import annotations

import base64
import io

from django_otp import devices_for_user
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from treasury.roles import TREASURER, has_role

from .models import Require2FA, SecuritySettings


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


def get_or_create_pending_totp(user) -> TOTPDevice:
    pending = TOTPDevice.objects.filter(user=user, confirmed=False, name="default").first()
    if pending:
        return pending
    # Remplace les brouillons précédents.
    TOTPDevice.objects.filter(user=user, confirmed=False).delete()
    return TOTPDevice.objects.create(user=user, name="default", confirmed=False)


def confirm_totp(device: TOTPDevice, token: str) -> bool:
    return device.verify_token(token)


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


def verify_user_token(user, token: str) -> bool:
    token = (token or "").strip().replace(" ", "")
    if not token:
        return False
    for device in devices_for_user(user, confirmed=True):
        if device.verify_token(token):
            return True
    return False


def totp_qr_data_uri(device: TOTPDevice, issuer: str = "Zenode Compta") -> str:
    import qrcode

    label = f"{issuer}:{device.user.get_username()}"
    uri = device.config_url
    # django-otp builds otpauth:// with username; ensure issuer is present.
    if "issuer=" not in uri:
        sep = "&" if "?" in uri else "?"
        uri = f"{uri}{sep}issuer={issuer}"
    img = qrcode.make(uri)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}", uri, label
