from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from .models import AuditEvent, SecuritySettings


def client_ip(request) -> str | None:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.META.get("REMOTE_ADDR") or None


def user_agent(request) -> str:
    return (request.META.get("HTTP_USER_AGENT") or "")[:400]


def log_event(
    request=None,
    *,
    action: str,
    actor=None,
    target: str = "",
    detail: str = "",
):
    ip = None
    ua = ""
    if request is not None:
        ip = client_ip(request)
        ua = user_agent(request)
        if actor is None and getattr(request, "user", None) and request.user.is_authenticated:
            actor = request.user
    AuditEvent.objects.create(
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        action=action,
        target=(target or "")[:255],
        ip=ip,
        user_agent=ua,
        detail=detail or "",
    )
    _maybe_purge()


def _maybe_purge():
    settings_obj = SecuritySettings.get()
    days = settings_obj.audit_retention_days
    if not days:
        return
    cutoff = timezone.now() - timedelta(days=days)
    AuditEvent.objects.filter(created_at__lt=cutoff).delete()
