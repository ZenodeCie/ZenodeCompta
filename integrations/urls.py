from django.urls import path

from . import views

app_name = "integrations"

urlpatterns = [
    path("", views.integration_list, name="list"),
    path("stripe/", views.stripe_detail, name="stripe"),
    path("stripe/sync/", views.stripe_sync_view, name="stripe_sync"),
    path("stripe/webhook/", views.stripe_webhook, name="stripe_webhook"),
    path("<str:provider>/evenements/", views.event_list, name="events"),
]
