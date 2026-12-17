"""Vues d'export / import de configuration Zenode Compta."""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.models import User
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from security.audit import log_event
from security.models import AuditEvent

from .backup import BackupError, export_zip_bytes, import_zip_bytes
from .roles import TREASURER, can_edit_books, require


class BackupImportForm(forms.Form):
    archive = forms.FileField(
        label="Fichier de sauvegarde",
        help_text="Archive .zip Zenode Compta (ou JSON d’export).",
    )
    confirm = forms.BooleanField(
        label="Je remplace toutes les données actuelles par cette sauvegarde",
        required=True,
    )

    def clean_archive(self):
        upload = self.cleaned_data["archive"]
        name = (upload.name or "").lower()
        if not (name.endswith(".zip") or name.endswith(".json")):
            raise forms.ValidationError("Le fichier doit être un .zip ou un .json.")
        if upload.size and upload.size > 100 * 1024 * 1024:
            raise forms.ValidationError("Fichier trop volumineux (max. 100 Mo).")
        return upload


def pick_login_user(preferred_username: str | None = None) -> User | None:
    if preferred_username:
        user = User.objects.filter(username=preferred_username, is_active=True).first()
        if user:
            return user
    user = (
        User.objects.filter(is_superuser=True, is_active=True).order_by("id").first()
        or User.objects.filter(groups__name=TREASURER, is_active=True).order_by("id").first()
        or User.objects.filter(is_active=True).order_by("id").first()
    )
    return user


def _read_upload(upload) -> bytes:
    chunks = []
    for chunk in upload.chunks():
        chunks.append(chunk)
    return b"".join(chunks)


@require(can_edit_books)
@require_GET
def backup_export(request):
    raw = export_zip_bytes()
    log_event(request, action=AuditEvent.Action.BACKUP_EXPORT)
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
    response = HttpResponse(raw, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="zenode-compta-{stamp}.zip"'
    response["Content-Length"] = str(len(raw))
    return response


@require(can_edit_books)
@require_http_methods(["GET", "POST"])
def backup_page(request):
    form = BackupImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if form.is_valid():
            preferred = request.user.get_username()
            try:
                import_zip_bytes(_read_upload(form.cleaned_data["archive"]))
            except BackupError as error:
                messages.error(request, str(error))
            except Exception:
                messages.error(
                    request,
                    "Impossible d'importer cette sauvegarde. Vérifiez le fichier.",
                )
            else:
                user = pick_login_user(preferred)
                log_event(
                    request,
                    action=AuditEvent.Action.BACKUP_IMPORT,
                    actor=user,
                    target=preferred or "",
                )
                if user:
                    login(request, user)
                    messages.success(
                        request,
                        "Sauvegarde restaurée. Vous êtes reconnecté avec le compte importé.",
                    )
                    return redirect("admin_home")
                messages.warning(
                    request,
                    "Sauvegarde restaurée, mais aucun utilisateur actif à reconnecter.",
                )
                return redirect("login")
        else:
            messages.error(request, "Corrigez le formulaire d'import.")

    return render(
        request,
        "administration/backup.html",
        {"form": form, "title": "Sauvegarde"},
    )
