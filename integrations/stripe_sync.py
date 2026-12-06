from datetime import datetime
from decimal import Decimal

import stripe
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from django.utils.timezone import make_aware

from treasury.models import Kind, PaymentMethod, Receipt, Transaction

from .models import ImportedEvent, Integration, Provider, StripeImportMode


class StripeError(Exception):
    pass


def get_stripe_integration():
    integration, _ = Integration.objects.get_or_create(
        provider=Provider.STRIPE,
        defaults={"import_mode": StripeImportMode.PAYOUTS},
    )
    return integration


def configure_stripe(integration: Integration):
    if not integration.api_key:
        raise StripeError("Clé API Stripe manquante.")
    stripe.api_key = integration.api_key


def cents_to_decimal(amount_cents):
    return (Decimal(amount_cents) / Decimal(100)).quantize(Decimal("0.01"))


def _ts_date(*candidates):
    for ts in candidates:
        if ts:
            return make_aware(datetime.fromtimestamp(ts)).date()
    return timezone.localdate()


def _payout_date(payout: dict):
    return _ts_date(payout.get("arrival_date"), payout.get("created"))


def _invoice_date(invoice: dict):
    transitions = invoice.get("status_transitions") or {}
    return _ts_date(transitions.get("paid_at"), invoice.get("created"))


def _payout_label(integration: Integration, payout: dict):
    payout_id = payout.get("id") or ""
    bits = [integration.label_prefix or "Stripe", "virement"]
    if payout_id:
        bits.append(payout_id)
    descriptor = payout.get("statement_descriptor") or payout.get("description")
    if descriptor:
        bits.append(f"– {descriptor}")
    return " ".join(bits)[:200]


def _invoice_label(integration: Integration, invoice: dict):
    number = invoice.get("number") or invoice.get("id")
    customer = invoice.get("customer_name") or invoice.get("customer_email") or ""
    bits = [integration.label_prefix or "Stripe", f"facture {number}"]
    if customer:
        bits.append(f"– {customer}")
    return " ".join(bits)[:200]


def attach_text_receipt(entry: Transaction, filename: str, body: str):
    content = ContentFile(body.encode("utf-8"), name=filename)
    Receipt.objects.create(transaction=entry, file=content, original_name=filename)


def _payout_receipt_body(payout: dict, amount: Decimal) -> str:
    arrival = _payout_date(payout).strftime("%d/%m/%Y")
    lines = [
        "Justificatif Stripe — virement vers le compte bancaire",
        "",
        f"Identifiant payout : {payout.get('id', '')}",
        f"Statut             : {payout.get('status', '')}",
        f"Montant net crédité: {amount} {(payout.get('currency') or 'eur').upper()}",
        f"Date d'arrivée     : {arrival}",
        "",
        "Montant net reçu par l'association (après frais / Managed Payments).",
    ]
    return "\n".join(lines) + "\n"


def _invoice_receipt_body(invoice: dict, amount: Decimal) -> str:
    lines = [
        "Justificatif Stripe — facture payée",
        "",
        f"Identifiant facture : {invoice.get('id', '')}",
        f"Numéro              : {invoice.get('number', '')}",
        f"Montant payé        : {amount} {(invoice.get('currency') or 'eur').upper()}",
        f"Client              : {invoice.get('customer_name') or invoice.get('customer_email') or ''}",
        "",
        "Montant brut de la facture (hors répartition des frais Stripe).",
    ]
    return "\n".join(lines) + "\n"


def import_paid_payout(integration: Integration, payout: dict):
    if not integration.imports_payouts:
        return None, False
    if payout.get("status") != "paid":
        return None, False
    amount_cents = payout.get("amount")
    if not amount_cents:
        return None, False
    if (payout.get("currency") or "eur").lower() != "eur":
        raise StripeError(
            f"Devise non supportée pour {payout.get('id')}: {payout.get('currency')}."
        )
    if not integration.account_id or not integration.category_id:
        raise StripeError("Compte ou catégorie Stripe non configurés.")

    external_id = f"payout:{payout['id']}"
    existing = (
        ImportedEvent.objects.filter(integration=integration, external_id=external_id)
        .select_related("transaction")
        .first()
    )
    if existing:
        return existing, False

    amount = cents_to_decimal(amount_cents)
    label = _payout_label(integration, payout)

    with transaction.atomic():
        entry = Transaction(
            date=_payout_date(payout),
            account=integration.account,
            kind=Kind.INCOME,
            amount=amount,
            category=integration.category,
            label=label,
            payee="Stripe",
            payment_method=PaymentMethod.TRANSFER,
            reference=payout.get("id", "")[:50],
            notes=f"Import Stripe payout {payout.get('id')} — montant net crédité en banque",
            reconciled=False,
        )
        entry.full_clean()
        entry.save()
        attach_text_receipt(
            entry,
            f"stripe-payout-{payout.get('id')}.txt",
            _payout_receipt_body(payout, amount),
        )
        event = ImportedEvent.objects.create(
            integration=integration,
            external_id=external_id,
            event_type="payout.paid",
            description=label,
            amount=amount,
            transaction=entry,
            raw={
                "id": payout.get("id"),
                "amount": payout.get("amount"),
                "arrival_date": payout.get("arrival_date"),
                "status": payout.get("status"),
            },
        )
    return event, True


def import_paid_invoice(integration: Integration, invoice: dict):
    if not integration.imports_invoices:
        return None, False
    if invoice.get("status") != "paid":
        return None, False
    amount_due = invoice.get("amount_paid")
    if amount_due is None:
        amount_due = invoice.get("total")
    if not amount_due:
        return None, False
    if (invoice.get("currency") or "eur").lower() != "eur":
        raise StripeError(
            f"Devise non supportée pour {invoice.get('id')}: {invoice.get('currency')}."
        )
    if not integration.account_id or not integration.category_id:
        raise StripeError("Compte ou catégorie Stripe non configurés.")

    external_id = f"invoice:{invoice['id']}"
    existing = (
        ImportedEvent.objects.filter(integration=integration, external_id=external_id)
        .select_related("transaction")
        .first()
    )
    if existing:
        return existing, False

    amount = cents_to_decimal(amount_due)
    label = _invoice_label(integration, invoice)

    with transaction.atomic():
        entry = Transaction(
            date=_invoice_date(invoice),
            account=integration.account,
            kind=Kind.INCOME,
            amount=amount,
            category=integration.category,
            label=label,
            payee=invoice.get("customer_name") or invoice.get("customer_email") or "Stripe",
            payment_method=PaymentMethod.CARD,
            reference=(invoice.get("number") or invoice.get("id") or "")[:50],
            notes=f"Import Stripe invoice {invoice.get('id')} — montant brut facturé",
            reconciled=False,
        )
        entry.full_clean()
        entry.save()
        attach_text_receipt(
            entry,
            f"stripe-invoice-{invoice.get('id')}.txt",
            _invoice_receipt_body(invoice, amount),
        )
        event = ImportedEvent.objects.create(
            integration=integration,
            external_id=external_id,
            event_type="invoice.paid",
            description=label,
            amount=amount,
            transaction=entry,
            raw={"id": invoice.get("id"), "number": invoice.get("number")},
        )
    return event, True


def sync_stripe(integration: Integration, limit=50):
    """Synchronise selon le mode choisi (payouts / factures / les deux)."""
    configure_stripe(integration)
    created = []

    if integration.imports_payouts:
        seen = 0
        for payout in stripe.Payout.list(
            status="paid", limit=min(limit, 100)
        ).auto_paging_iter():
            seen += 1
            if seen > limit:
                break
            event, was_created = import_paid_payout(integration, payout)
            if was_created:
                created.append(event)

    if integration.imports_invoices:
        seen = 0
        for invoice in stripe.Invoice.list(
            status="paid", limit=min(limit, 100)
        ).auto_paging_iter():
            seen += 1
            if seen > limit:
                break
            event, was_created = import_paid_invoice(integration, invoice)
            if was_created:
                created.append(event)

    integration.last_synced_at = timezone.now()
    integration.save(update_fields=["last_synced_at"])
    return created


# Compat pour anciens imports de tests / code
def sync_recent_payouts(integration: Integration, limit=50):
    return sync_stripe(integration, limit=limit)


def handle_webhook_event(integration: Integration, event: dict):
    event_type = event.get("type")
    data = event.get("data", {}).get("object", {})
    if event_type == "payout.paid":
        imported, _ = import_paid_payout(integration, data)
        return imported
    if event_type in {"invoice.paid", "invoice.payment_succeeded"}:
        imported, _ = import_paid_invoice(integration, data)
        return imported
    return None


def construct_webhook_event(payload: bytes, signature: str, integration: Integration):
    if not integration.webhook_secret:
        raise StripeError("Secret webhook Stripe manquant.")
    return stripe.Webhook.construct_event(payload, signature, integration.webhook_secret)


def purge_imported_invoices(integration: Integration) -> int:
    """Supprime les factures importées et leurs écritures (garde les payouts)."""
    from treasury.models import Receipt

    events = ImportedEvent.objects.filter(
        integration=integration, external_id__startswith="invoice:"
    )
    tx_ids = list(events.exclude(transaction_id=None).values_list("transaction_id", flat=True))
    count = len(tx_ids)
    if tx_ids:
        Receipt.objects.filter(transaction_id__in=tx_ids).delete()
        Transaction.objects.filter(pk__in=tx_ids).delete()
    events.delete()
    return count
