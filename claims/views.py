from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from treasury.roles import can_edit_books, can_submit_claims, can_view_books, require

from . import services
from .forms import ClaimForm, ClaimLineForm, PaymentForm, WaiveForm
from .models import ClaimLine, ExpenseClaim

Status = ExpenseClaim.Status


def visible_claims(user):
    if can_view_books(user):
        return ExpenseClaim.objects.all()
    return ExpenseClaim.objects.filter(requester=user)


def is_owner_or_treasurer(user, claim):
    return can_edit_books(user) or (claim.requester_id == user.pk and can_submit_claims(user))


def get_claim(request, pk):
    return get_object_or_404(visible_claims(request.user).select_related("requester"), pk=pk)


@login_required
def claim_list(request):
    claims = visible_claims(request.user).select_related("requester")
    claims = claims.annotate(amount=Sum("lines__amount"))
    status = request.GET.get("statut")
    if status in Status.values:
        claims = claims.filter(status=status)
    return render(
        request,
        "claims/claim_list.html",
        {"claims": claims, "statuses": Status.choices, "current_status": status},
    )


@require(can_submit_claims)
def claim_create(request):
    on_behalf = can_edit_books(request.user)
    claim = ExpenseClaim(requester=request.user)
    form = ClaimForm(request.POST or None, instance=claim, on_behalf=on_behalf)
    if request.method == "POST" and form.is_valid():
        claim = form.save()
        messages.success(request, "Note de frais créée, ajoutez-y vos dépenses.")
        return redirect(claim)
    return render(
        request,
        "form.html",
        {"form": form, "title": "Nouvelle note de frais", "cancel_url": reverse("claims:list")},
    )


@login_required
def claim_update(request, pk):
    claim = get_claim(request, pk)
    if not (claim.is_editable and is_owner_or_treasurer(request.user, claim)):
        raise PermissionDenied
    form = ClaimForm(request.POST or None, instance=claim, on_behalf=can_edit_books(request.user))
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Note de frais mise à jour.")
        return redirect(claim)
    return render(
        request,
        "form.html",
        {"form": form, "title": f"Modifier {claim.number}", "cancel_url": claim.get_absolute_url()},
    )


def render_detail(request, claim, line_form=None, status=200):
    user = request.user
    can_edit = claim.is_editable and is_owner_or_treasurer(user, claim)
    payments = claim.payments.select_related("transaction", "transaction__account").order_by(
        "date", "id"
    )
    context = {
        "claim": claim,
        "lines": claim.lines.select_related("category", "receipt", "transaction"),
        "claim_payments": payments,
        "amount_paid": claim.amount_paid,
        "amount_remaining": claim.amount_remaining,
        "can_edit": can_edit,
        "can_review": can_edit_books(user),
        "can_reopen": claim.status == Status.REJECTED and is_owner_or_treasurer(user, claim),
        "line_form": (line_form or ClaimLineForm()) if can_edit else None,
    }
    if claim.can_receive_payment and can_edit_books(user):
        context["payment_form"] = PaymentForm(remaining=claim.amount_remaining)
        if claim.status == Status.APPROVED and not claim.payments.exists():
            context["waive_form"] = WaiveForm()
    return render(request, "claims/claim_detail.html", context, status=status)


@login_required
def claim_detail(request, pk):
    return render_detail(request, get_claim(request, pk))


@require_POST
@login_required
def claim_delete(request, pk):
    claim = get_claim(request, pk)
    if not (claim.is_editable and is_owner_or_treasurer(request.user, claim)):
        raise PermissionDenied
    for line in claim.lines.select_related("receipt"):
        if line.receipt:
            line.receipt.delete()
    claim.delete()
    messages.success(request, "Note de frais supprimée.")
    return redirect("claims:list")


@require_POST
@login_required
def line_add(request, pk):
    claim = get_claim(request, pk)
    if not (claim.is_editable and is_owner_or_treasurer(request.user, claim)):
        raise PermissionDenied
    form = ClaimLineForm(request.POST, request.FILES, instance=ClaimLine(claim=claim))
    if form.is_valid():
        form.save()
        messages.success(request, "Dépense ajoutée.")
        return redirect(claim)
    return render_detail(request, claim, line_form=form, status=400)


@require_POST
@login_required
def line_delete(request, pk, line_pk):
    claim = get_claim(request, pk)
    if not (claim.is_editable and is_owner_or_treasurer(request.user, claim)):
        raise PermissionDenied
    line = get_object_or_404(claim.lines.select_related("receipt"), pk=line_pk)
    if line.receipt:
        line.receipt.delete()
    line.delete()
    messages.success(request, "Dépense retirée.")
    return redirect(claim)


@require_POST
@login_required
def claim_action(request, pk, action):
    claim = get_claim(request, pk)
    user = request.user

    try:
        if action == "soumettre" and is_owner_or_treasurer(user, claim):
            services.submit(claim)
            messages.success(request, "Note soumise au trésorier.")
        elif action == "rouvrir" and is_owner_or_treasurer(user, claim):
            services.reopen(claim)
            messages.success(request, "La note est de nouveau modifiable.")
        elif not can_edit_books(user):
            raise PermissionDenied
        elif action == "valider":
            services.approve(claim, user)
            messages.success(request, "Note validée.")
        elif action == "refuser":
            services.reject(claim, user, request.POST.get("comment", "")[:255])
            messages.success(request, "Note refusée.")
        elif action == "rembourser":
            form = PaymentForm(request.POST, remaining=claim.amount_remaining)
            if not form.is_valid():
                messages.error(request, "Formulaire de paiement invalide.")
                for errors in form.errors.values():
                    for error in errors:
                        messages.error(request, error)
                return redirect(claim)
            services.pay(
                claim,
                form.cleaned_data["account"],
                form.cleaned_data["date"],
                form.cleaned_data["payment_method"],
                form.cleaned_data["amount"],
            )
            claim.refresh_from_db()
            if claim.status == Status.PAID:
                messages.success(request, "Remboursement intégral enregistré.")
            else:
                messages.success(
                    request,
                    f"Remboursement partiel enregistré. Reste dû : {claim.amount_remaining:.2f} €.",
                )
        elif action == "abandonner":
            form = WaiveForm(request.POST)
            if not form.is_valid():
                raise services.ClaimError("Date d'abandon invalide.")
            services.waive(claim, user, form.cleaned_data["date"])
            messages.success(request, "Abandon de frais enregistré.")
        else:
            raise PermissionDenied
    except services.ClaimError as error:
        messages.error(request, str(error))

    return redirect(claim)
