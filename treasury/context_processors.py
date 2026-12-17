import os

from .models import Organization
from .roles import can_edit_books, can_submit_claims, can_view_books

# URL name (with namespace if any) → sidebar section id.
SETTINGS_NAV_BY_URL = {
    "admin_home": "overview",
    "admin_organization": "organization",
    "admin_user_list": "users",
    "admin_user_create": "users",
    "admin_user_edit": "users",
    "admin_backup": "backup",
    "admin_accounts": "accounts",
    "admin_recurring": "recurring",
    "category_list": "categories",
    "category_create": "categories",
    "category_update": "categories",
    "fiscalyear_list": "fiscalyears",
    "fiscalyear_create": "fiscalyears",
    "fiscalyear_update": "fiscalyears",
    "fiscalyear_toggle_closed": "fiscalyears",
    "integrations:list": "integrations",
    "integrations:stripe": "integrations",
    "integrations:events": "integrations",
    "security:account": "security",
    "security:audit": "security",
}


def roles(request):
    user = request.user
    org = None
    try:
        if Organization.configured():
            org = Organization.get()
    except Exception:
        org = None
    return {
        "can_view_books": can_view_books(user),
        "can_edit_books": can_edit_books(user),
        "can_submit_claims": can_submit_claims(user),
        "organization": org,
        "is_beta": os.environ.get("APP_ENV", "").lower() == "beta",
    }


def settings_shell(request):
    """Active le shell Paramètres (sidebar) pour les écrans d'administration."""
    match = getattr(request, "resolver_match", None)
    user = getattr(request, "user", None)
    empty = {"in_settings": False, "settings_nav": ""}
    if not match or not user or not user.is_authenticated or not can_edit_books(user):
        return empty

    key = f"{match.namespace}:{match.url_name}" if match.namespace else match.url_name
    nav = SETTINGS_NAV_BY_URL.get(key)
    if not nav:
        return empty
    return {"in_settings": True, "settings_nav": nav}
