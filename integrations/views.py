import logging

import stripe
from django.contrib import messages
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from security.audit import log_event
from security.models import AuditEvent
from treasury.roles import can_edit_books, require

from . import stripe_sync
from .forms import StripeSettingsForm
from .models import ImportedEvent, Integration

logger = logging.getLogger(__name__)


@require(can_edit_books)
def integration_list(request):
    stripe_integration = stripe_sync.get_stripe_integration()
    return render(
        request,
        "integrations/list.html",
        {
            "integrations": [
                {
                    "provider": stripe_integration,
                    "ready": stripe_integration.is_ready,
                    "events": stripe_integration.events.count(),
                }
            ]
        },
    )


@require(can_edit_books)
def stripe_detail(request):
    integration = stripe_sync.get_stripe_integration()
    form = StripeSettingsForm(request.POST or None, instance=integration)
    if request.method == "POST" and form.is_valid():
        mode = form.cleaned_data.get("import_mode")
        purge = form.cleaned_data.get("purge_invoices")
        form.save()
        if purge and mode == "payouts":
            removed = stripe_sync.purge_imported_invoices(integration)
            if removed:
                messages.success(
                    request,
                    f"Configuration enregistrée. {removed} facture(s) importée(s) supprimée(s) "
                    "(doublons évités).",
                )
            else:
                messages.success(request, "Configuration Stripe enregistrée.")
        else:
            messages.success(request, "Configuration Stripe enregistrée.")
        log_event(
            request,
            action=AuditEvent.Action.STRIPE_CONFIG,
            detail=f"mode={mode} enabled={integration.is_enabled}",
        )
        return redirect("integrations:stripe")

    webhook_url = request.build_absolute_uri(reverse("integrations:stripe_webhook"))
    recent = integration.events.select_related("transaction")[:20]
    return render(
        request,
        "integrations/stripe.html",
        {
            "integration": integration,
            "form": form,
            "webhook_url": webhook_url,
            "recent": recent,
        },
    )


@require_POST
@require(can_edit_books)
def stripe_sync_view(request):
    integration = stripe_sync.get_stripe_integration()
    if not integration.is_ready:
        messages.error(
            request,
            "Activez Stripe et renseignez la clé API, le compte et la catégorie.",
        )
        return redirect("integrations:stripe")
    try:
        created = stripe_sync.sync_stripe(integration)
    except stripe_sync.StripeError as error:
        messages.error(request, str(error))
    except stripe.StripeError as error:
        messages.error(request, f"Erreur Stripe : {error.user_message or error}")
    else:
        count = len(created)
        log_event(
            request,
            action=AuditEvent.Action.STRIPE_SYNC,
            detail=f"created={count}",
        )
        if count:
            messages.success(request, f"{count} écriture(s) Stripe importée(s).")
        else:
            messages.success(request, "Rien de nouveau à importer selon le mode choisi.")
    return redirect("integrations:stripe")


@csrf_exempt
@require_POST
def stripe_webhook(request):
    integration = stripe_sync.get_stripe_integration()
    if not integration.is_enabled:
        return HttpResponse(status=503)
    signature = request.META.get("HTTP_STRIPE_SIGNATURE", "")
    try:
        event = stripe_sync.construct_webhook_event(request.body, signature, integration)
        stripe_sync.handle_webhook_event(integration, event)
    except stripe_sync.StripeError as error:
        logger.warning("Stripe webhook rejected: %s", error)
        return HttpResponseBadRequest(str(error))
    except stripe.SignatureVerificationError:
        return HttpResponseBadRequest("Signature invalide.")
    except Exception:
        logger.exception("Stripe webhook failed")
        return HttpResponse(status=500)
    return HttpResponse(status=200)


@require(can_edit_books)
def event_list(request, provider):
    integration = get_object_or_404(Integration, provider=provider)
    events = ImportedEvent.objects.filter(integration=integration).select_related(
        "transaction", "transaction__account", "transaction__category"
    )
    return render(
        request,
        "integrations/events.html",
        {"integration": integration, "events": events},
    )
