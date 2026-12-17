"""Export / import complet de l'instance Zenode Compta (données + justificatifs)."""

from __future__ import annotations

import json
import zipfile
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.db import connection, transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from claims.models import ClaimLine, ClaimPayment, ExpenseClaim
from integrations.models import ImportedEvent, Integration
from security.models import AuditEvent, LoginLockout, Require2FA, SecuritySettings
from security.otp import user_has_2fa
from treasury.models import (
    Account,
    Category,
    FiscalYear,
    Organization,
    Receipt,
    RecurringPayment,
    Transaction,
    Transfer,
)

FORMAT_VERSION = 1
EXPORT_FILENAME = "zenode-export.json"


class BackupError(Exception):
    pass


def _json_default(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Non sérialisable : {type(value)!r}")


def _d(value):
    if value in (None, ""):
        return None
    return Decimal(str(value))


def _date(value):
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    parsed = parse_date(str(value)[:10])
    if not parsed:
        raise BackupError(f"Date invalide : {value}")
    return parsed


def _dt(value):
    if not value:
        return None
    parsed = parse_datetime(str(value))
    if parsed is None:
        raise BackupError(f"Date/heure invalide : {value}")
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def build_export_payload() -> dict:
    users = []
    for user in User.objects.order_by("id"):
        users.append(
            {
                "id": user.pk,
                "username": user.username,
                "password": user.password,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "email": user.email,
                "is_active": user.is_active,
                "is_staff": user.is_staff,
                "is_superuser": user.is_superuser,
                "date_joined": user.date_joined,
                "groups": list(user.groups.values_list("name", flat=True)),
                "two_factor_enabled": user_has_2fa(user),
            }
        )

    org = Organization.get()
    sec = SecuritySettings.get()
    security_settings = {
        "require_2fa": sec.require_2fa,
        "max_failed_logins": sec.max_failed_logins,
        "lockout_minutes": sec.lockout_minutes,
        "session_idle_minutes": sec.session_idle_minutes,
        "audit_retention_days": sec.audit_retention_days,
    }
    integrations = []
    for item in Integration.objects.select_related("account", "category").order_by("id"):
        integrations.append(
            {
                "id": item.pk,
                "provider": item.provider,
                "is_enabled": item.is_enabled,
                "api_key": item.api_key or "",
                "webhook_secret": item.webhook_secret or "",
                "account_id": item.account_id,
                "category_id": item.category_id,
                "import_mode": item.import_mode,
                "label_prefix": item.label_prefix,
                "last_synced_at": item.last_synced_at,
            }
        )

    return {
        "format_version": FORMAT_VERSION,
        "exported_at": timezone.now().isoformat(),
        "organization": {
            "name": org.name,
            "is_configured": org.is_configured,
            "configured_at": org.configured_at,
        },
        "groups": list(Group.objects.order_by("name").values_list("name", flat=True)),
        "users": users,
        "security_settings": security_settings,
        "fiscal_years": [
            {
                "id": y.pk,
                "label": y.label,
                "start_date": y.start_date,
                "end_date": y.end_date,
                "is_closed": y.is_closed,
            }
            for y in FiscalYear.objects.order_by("id")
        ],
        "accounts": [
            {
                "id": a.pk,
                "name": a.name,
                "type": a.type,
                "iban": a.iban,
                "opening_balance": a.opening_balance,
                "opening_date": a.opening_date,
                "is_active": a.is_active,
            }
            for a in Account.objects.order_by("id")
        ],
        "categories": [
            {
                "id": c.pk,
                "name": c.name,
                "kind": c.kind,
                "is_active": c.is_active,
            }
            for c in Category.objects.order_by("id")
        ],
        "recurring_payments": [
            {
                "id": r.pk,
                "label": r.label,
                "kind": r.kind,
                "account_id": r.account_id,
                "category_id": r.category_id,
                "amount": r.amount,
                "payee": r.payee,
                "payment_method": r.payment_method,
                "frequency": r.frequency,
                "start_date": r.start_date,
                "next_date": r.next_date,
                "end_date": r.end_date,
                "is_active": r.is_active,
                "notes": r.notes,
                "created_at": r.created_at,
            }
            for r in RecurringPayment.objects.order_by("id")
        ],
        "transfers": [
            {
                "id": t.pk,
                "date": t.date,
                "from_account_id": t.from_account_id,
                "to_account_id": t.to_account_id,
                "amount": t.amount,
                "label": t.label,
                "reference": t.reference,
                "created_at": t.created_at,
            }
            for t in Transfer.objects.order_by("id")
        ],
        "transactions": [
            {
                "id": t.pk,
                "date": t.date,
                "account_id": t.account_id,
                "kind": t.kind,
                "amount": t.amount,
                "category_id": t.category_id,
                "label": t.label,
                "payee": t.payee,
                "payment_method": t.payment_method,
                "reference": t.reference,
                "reconciled": t.reconciled,
                "notes": t.notes,
                "recurring_payment_id": t.recurring_payment_id,
                "created_at": t.created_at,
            }
            for t in Transaction.objects.order_by("id")
        ],
        "receipts": [
            {
                "id": r.pk,
                "file": r.file.name if r.file else "",
                "original_name": r.original_name,
                "transaction_id": r.transaction_id,
                "uploaded_at": r.uploaded_at,
            }
            for r in Receipt.objects.order_by("id")
        ],
        "expense_claims": [
            {
                "id": c.pk,
                "title": c.title,
                "requester_id": c.requester_id,
                "requester_name": c.requester_name,
                "status": c.status,
                "notes": c.notes,
                "created_at": c.created_at,
                "submitted_at": c.submitted_at,
                "reviewed_by_id": c.reviewed_by_id,
                "reviewed_at": c.reviewed_at,
                "review_comment": c.review_comment,
                "settled_on": c.settled_on,
            }
            for c in ExpenseClaim.objects.order_by("id")
        ],
        "claim_lines": [
            {
                "id": line.pk,
                "claim_id": line.claim_id,
                "date": line.date,
                "description": line.description,
                "category_id": line.category_id,
                "amount": line.amount,
                "receipt_id": line.receipt_id,
                "transaction_id": line.transaction_id,
            }
            for line in ClaimLine.objects.order_by("id")
        ],
        "claim_payments": [
            {
                "id": p.pk,
                "claim_id": p.claim_id,
                "transaction_id": p.transaction_id,
                "amount": p.amount,
                "date": p.date,
                "created_at": p.created_at,
            }
            for p in ClaimPayment.objects.order_by("id")
        ],
        "integrations": integrations,
        "imported_events": [
            {
                "id": e.pk,
                "integration_id": e.integration_id,
                "external_id": e.external_id,
                "event_type": e.event_type,
                "description": e.description,
                "amount": e.amount,
                "transaction_id": e.transaction_id,
                "raw": e.raw,
                "created_at": e.created_at,
            }
            for e in ImportedEvent.objects.order_by("id")
        ],
    }


def export_zip_bytes() -> bytes:
    payload = build_export_payload()
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            EXPORT_FILENAME,
            json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default),
        )
        from django.conf import settings

        media_root = Path(settings.MEDIA_ROOT)
        for receipt in Receipt.objects.exclude(file="").exclude(file=None):
            name = receipt.file.name
            if not name:
                continue
            path = media_root / name
            if path.is_file():
                archive.write(path, arcname=f"media/{name}")
    return buffer.getvalue()


def _reset_sequences(models):
    with connection.cursor() as cursor:
        for model in models:
            table = model._meta.db_table
            if connection.vendor == "sqlite":
                cursor.execute(f"SELECT MAX(id) FROM {table}")
                row = cursor.fetchone()
                max_id = row[0] or 0
                cursor.execute(
                    "INSERT OR IGNORE INTO sqlite_sequence(name, seq) VALUES (?, ?)",
                    [table, max_id],
                )
                cursor.execute(
                    "UPDATE sqlite_sequence SET seq = ? WHERE name = ?",
                    [max_id, table],
                )
            elif connection.vendor == "postgresql":
                cursor.execute(
                    "SELECT setval(pg_get_serial_sequence(%s, 'id'), "
                    "COALESCE((SELECT MAX(id) FROM " + table + "), 1), true)",
                    [table],
                )


def _wipe():
    # Children first (PROTECT / CASCADE safe order)
    ClaimPayment.objects.all().delete()
    ClaimLine.objects.all().delete()
    ExpenseClaim.objects.all().delete()
    ImportedEvent.objects.all().delete()
    Integration.objects.all().delete()
    Receipt.objects.all().delete()
    Transaction.objects.all().delete()
    Transfer.objects.all().delete()
    RecurringPayment.objects.all().delete()
    Category.objects.all().delete()
    Account.objects.all().delete()
    FiscalYear.objects.all().delete()
    Organization.objects.all().delete()
    AuditEvent.objects.all().delete()
    LoginLockout.objects.all().delete()
    SecuritySettings.objects.all().delete()
    User.objects.all().delete()
    # Keep role group names; memberships cleared with users
    # Devices A2F (otp_*) sont liés aux users et disparaissent avec eux.


@transaction.atomic
def import_payload(payload: dict, media_files: dict[str, bytes] | None = None):
    if not isinstance(payload, dict):
        raise BackupError("Fichier de sauvegarde invalide.")
    version = payload.get("format_version")
    if version != FORMAT_VERSION:
        raise BackupError(
            f"Version de sauvegarde non supportée ({version}). Attendu : {FORMAT_VERSION}."
        )

    from treasury.setup import ensure_role_groups

    media_files = media_files or {}
    _wipe()
    ensure_role_groups()

    for name in payload.get("groups") or []:
        Group.objects.get_or_create(name=name)

    groups = {g.name: g for g in Group.objects.all()}
    for row in payload.get("users") or []:
        user = User(
            id=row["id"],
            username=row["username"],
            password=row.get("password") or "",
            first_name=row.get("first_name") or "",
            last_name=row.get("last_name") or "",
            email=row.get("email") or "",
            is_active=bool(row.get("is_active", True)),
            is_staff=bool(row.get("is_staff", False)),
            is_superuser=bool(row.get("is_superuser", False)),
            date_joined=_dt(row.get("date_joined")) or timezone.now(),
        )
        user.save()
        for group_name in row.get("groups") or []:
            if group_name in groups:
                user.groups.add(groups[group_name])

    org_data = payload.get("organization") or {}
    org = Organization(pk=1)
    org.name = org_data.get("name") or ""
    org.is_configured = bool(org_data.get("is_configured", True))
    org.configured_at = _dt(org_data.get("configured_at")) or (
        timezone.now() if org.is_configured else None
    )
    org.save()

    sec_data = payload.get("security_settings") or {}
    sec = SecuritySettings(pk=1)
    sec.require_2fa = sec_data.get("require_2fa") or Require2FA.OFF
    if "max_failed_logins" in sec_data:
        sec.max_failed_logins = int(sec_data["max_failed_logins"])
    else:
        sec.max_failed_logins = 5
    if "lockout_minutes" in sec_data:
        sec.lockout_minutes = int(sec_data["lockout_minutes"])
    else:
        sec.lockout_minutes = 15
    sec.session_idle_minutes = (
        int(sec_data["session_idle_minutes"]) if "session_idle_minutes" in sec_data else 0
    )
    sec.audit_retention_days = (
        int(sec_data["audit_retention_days"]) if "audit_retention_days" in sec_data else 365
    )
    sec.save()

    for row in payload.get("fiscal_years") or []:
        FiscalYear(
            id=row["id"],
            label=row["label"],
            start_date=_date(row["start_date"]),
            end_date=_date(row["end_date"]),
            is_closed=bool(row.get("is_closed", False)),
        ).save()

    for row in payload.get("accounts") or []:
        Account(
            id=row["id"],
            name=row["name"],
            type=row.get("type") or Account.Type.BANK,
            iban=row.get("iban") or "",
            opening_balance=_d(row.get("opening_balance")) or Decimal("0.00"),
            opening_date=_date(row["opening_date"]),
            is_active=bool(row.get("is_active", True)),
        ).save()

    for row in payload.get("categories") or []:
        Category(
            id=row["id"],
            name=row["name"],
            kind=row["kind"],
            is_active=bool(row.get("is_active", True)),
        ).save()

    for row in payload.get("recurring_payments") or []:
        RecurringPayment(
            id=row["id"],
            label=row["label"],
            kind=row["kind"],
            account_id=row["account_id"],
            category_id=row["category_id"],
            amount=_d(row["amount"]),
            payee=row.get("payee") or "",
            payment_method=row.get("payment_method") or "transfer",
            frequency=row.get("frequency") or "monthly",
            start_date=_date(row["start_date"]),
            next_date=_date(row["next_date"]),
            end_date=_date(row.get("end_date")),
            is_active=bool(row.get("is_active", True)),
            notes=row.get("notes") or "",
            created_at=_dt(row.get("created_at")) or timezone.now(),
        ).save()

    for row in payload.get("transfers") or []:
        Transfer(
            id=row["id"],
            date=_date(row["date"]),
            from_account_id=row["from_account_id"],
            to_account_id=row["to_account_id"],
            amount=_d(row["amount"]),
            label=row.get("label") or "",
            reference=row.get("reference") or "",
            created_at=_dt(row.get("created_at")) or timezone.now(),
        ).save()

    for row in payload.get("transactions") or []:
        Transaction(
            id=row["id"],
            date=_date(row["date"]),
            account_id=row["account_id"],
            kind=row["kind"],
            amount=_d(row["amount"]),
            category_id=row["category_id"],
            label=row["label"],
            payee=row.get("payee") or "",
            payment_method=row.get("payment_method") or "transfer",
            reference=row.get("reference") or "",
            reconciled=bool(row.get("reconciled", False)),
            notes=row.get("notes") or "",
            recurring_payment_id=row.get("recurring_payment_id"),
            created_at=_dt(row.get("created_at")) or timezone.now(),
        ).save()

    from django.core.files.storage import default_storage

    for row in payload.get("receipts") or []:
        receipt = Receipt(
            id=row["id"],
            original_name=row.get("original_name") or "",
            transaction_id=row.get("transaction_id"),
            uploaded_at=_dt(row.get("uploaded_at")) or timezone.now(),
        )
        file_name = row.get("file") or f"receipts/restored-{row['id']}.pdf"
        raw = media_files.get(file_name) or media_files.get(f"media/{file_name}")
        if raw is None:
            # Keep FK integrity even if a media blob was missing from the archive.
            raw = b"%PDF-1.1\n%%EOF\n"
            if not row.get("file"):
                file_name = f"receipts/restored-{row['id']}.pdf"
        if default_storage.exists(file_name):
            default_storage.delete(file_name)
        saved = default_storage.save(file_name, ContentFile(raw))
        receipt.file.name = saved
        receipt.save()

    for row in payload.get("expense_claims") or []:
        ExpenseClaim(
            id=row["id"],
            title=row["title"],
            requester_id=row.get("requester_id"),
            requester_name=row.get("requester_name") or "",
            status=row.get("status") or "draft",
            notes=row.get("notes") or "",
            created_at=_dt(row.get("created_at")) or timezone.now(),
            submitted_at=_dt(row.get("submitted_at")),
            reviewed_by_id=row.get("reviewed_by_id"),
            reviewed_at=_dt(row.get("reviewed_at")),
            review_comment=row.get("review_comment") or "",
            settled_on=_date(row.get("settled_on")),
        ).save()

    for row in payload.get("claim_lines") or []:
        ClaimLine(
            id=row["id"],
            claim_id=row["claim_id"],
            date=_date(row["date"]),
            description=row["description"],
            category_id=row["category_id"],
            amount=_d(row["amount"]),
            receipt_id=row.get("receipt_id"),
            transaction_id=row.get("transaction_id"),
        ).save()

    for row in payload.get("claim_payments") or []:
        ClaimPayment(
            id=row["id"],
            claim_id=row["claim_id"],
            transaction_id=row["transaction_id"],
            amount=_d(row["amount"]),
            date=_date(row["date"]),
            created_at=_dt(row.get("created_at")) or timezone.now(),
        ).save()

    for row in payload.get("integrations") or []:
        integration = Integration(
            id=row["id"],
            provider=row["provider"],
            is_enabled=bool(row.get("is_enabled", False)),
            account_id=row.get("account_id"),
            category_id=row.get("category_id"),
            import_mode=row.get("import_mode") or "payouts",
            label_prefix=row.get("label_prefix") or "Stripe",
            last_synced_at=_dt(row.get("last_synced_at")),
        )
        integration.save()
        if row.get("api_key"):
            integration.api_key = row["api_key"]
        if row.get("webhook_secret"):
            integration.webhook_secret = row["webhook_secret"]
        integration.save()

    for row in payload.get("imported_events") or []:
        ImportedEvent(
            id=row["id"],
            integration_id=row["integration_id"],
            external_id=row["external_id"],
            event_type=row.get("event_type") or "",
            description=row.get("description") or "",
            amount=_d(row.get("amount")),
            transaction_id=row.get("transaction_id"),
            raw=row.get("raw") or {},
            created_at=_dt(row.get("created_at")) or timezone.now(),
        ).save()

    _reset_sequences(
        [
            User,
            Organization,
            FiscalYear,
            Account,
            Category,
            RecurringPayment,
            Transfer,
            Transaction,
            Receipt,
            ExpenseClaim,
            ClaimLine,
            ClaimPayment,
            Integration,
            ImportedEvent,
        ]
    )

    if not Organization.objects.filter(pk=1, is_configured=True).exists():
        org = Organization.get()
        org.is_configured = True
        org.configured_at = timezone.now()
        org.save(update_fields=["is_configured", "configured_at"])


def import_zip_bytes(raw: bytes):
    payload = None
    media: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            names = archive.namelist()
            json_name = next(
                (
                    n
                    for n in names
                    if n.rstrip("/").endswith(EXPORT_FILENAME) or n.endswith(".json")
                ),
                None,
            )
            if not json_name:
                raise BackupError("Archive sans fichier JSON de sauvegarde.")
            payload = json.loads(archive.read(json_name).decode("utf-8"))
            for name in names:
                if name.startswith("media/") and not name.endswith("/"):
                    content = archive.read(name)
                    relative = name[len("media/") :]
                    media[relative] = content
                    media[name] = content
    except zipfile.BadZipFile:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as error:
            raise BackupError("Fichier ZIP ou JSON invalide.") from error

    if payload is None:
        raise BackupError("Sauvegarde vide.")
    import_payload(payload, media)
    return payload
