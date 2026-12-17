from django.urls import path

from . import views

app_name = "security"

urlpatterns = [
    path("securite/", views.account_security, name="account"),
    path("connexion/a2f/", views.verify_otp, name="verify_otp"),
    path("administration/securite/", views.admin_security, name="admin"),
    path("administration/securite/audit/", views.admin_audit, name="audit"),
]
