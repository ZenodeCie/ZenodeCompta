from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from .audit import log_event
from .models import AuditEvent, LoginLockout, SecuritySettings


def _key(username: str) -> str:
    return (username or "").strip().lower()


def get_lockout(username: str) -> LoginLockout | None:
    key = _key(username)
    if not key:
        return None
    return LoginLockout.objects.filter(username=key).first()


def is_locked(username: str) -> bool:
    row = get_lockout(username)
    if not row:
        return False
    if row.is_locked:
        return True
    if row.locked_until and row.locked_until <= timezone.now():
        row.failed_count = 0
        row.locked_until = None
        row.save(update_fields=["failed_count", "locked_until", "updated_at"])
    return False


def locked_until(username: str):
    row = get_lockout(username)
    if row and row.is_locked:
        return row.locked_until
    return None


def record_failure(request, username: str):
    settings_obj = SecuritySettings.get()
    key = _key(username)
    if not key:
        return
    log_event(
        request,
        action=AuditEvent.Action.LOGIN_FAILURE,
        target=key,
    )
    max_fails = settings_obj.max_failed_logins
    if not max_fails:
        return

    row, _ = LoginLockout.objects.get_or_create(username=key)
    if row.is_locked:
        return
    row.failed_count += 1
    if row.failed_count >= max_fails:
        minutes = max(settings_obj.lockout_minutes, 1)
        row.locked_until = timezone.now() + timedelta(minutes=minutes)
        row.save(update_fields=["failed_count", "locked_until", "updated_at"])
        log_event(
            request,
            action=AuditEvent.Action.LOCKOUT,
            target=key,
            detail=f"Verrouillé {minutes} min après {row.failed_count} échecs",
        )
    else:
        row.save(update_fields=["failed_count", "updated_at"])


def clear_failures(username: str):
    key = _key(username)
    if not key:
        return
    LoginLockout.objects.filter(username=key).delete()
