from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from security.views import ZenodeLoginView, logout_and_audit
from treasury import administration as office
from treasury import backup_views
from treasury.setup import SetupView
from zenode.admin_site import brand_admin

brand_admin()

urlpatterns = [
    path("configuration/", SetupView.as_view(), name="setup"),
    path("administration/", office.admin_home, name="admin_home"),
    path("administration/association/", office.organization_edit, name="admin_organization"),
    path("administration/utilisateurs/", office.user_list, name="admin_user_list"),
    path(
        "administration/utilisateurs/nouveau/",
        office.user_create,
        name="admin_user_create",
    ),
    path(
        "administration/utilisateurs/<int:pk>/",
        office.user_edit,
        name="admin_user_edit",
    ),
    path(
        "administration/utilisateurs/<int:pk>/toggle/",
        office.user_toggle_active,
        name="admin_user_toggle",
    ),
    path("administration/sauvegarde/", backup_views.backup_page, name="admin_backup"),
    path(
        "administration/sauvegarde/exporter/",
        backup_views.backup_export,
        name="admin_backup_export",
    ),
    path("administration/comptes/", office.admin_accounts, name="admin_accounts"),
    path(
        "administration/paiements-reguliers/",
        office.admin_recurring,
        name="admin_recurring",
    ),

    # Django admin technique conservé hors menu (dépannage avancé).
    path("_django/", admin.site.urls),
    path("connexion/", ZenodeLoginView.as_view(), name="login"),
    path("deconnexion/", logout_and_audit, name="logout"),
    path(
        "mot-de-passe/",
        auth_views.PasswordChangeView.as_view(success_url="/"),
        name="password_change",
    ),
    path("", include("security.urls")),
    path("", include("reports.urls")),
    path("", include("treasury.urls")),
    path("notes-de-frais/", include("claims.urls")),
    path("integrations/", include("integrations.urls")),
]
