from django.urls import path, re_path

from . import views

app_name = "claims"

urlpatterns = [
    path("", views.claim_list, name="list"),
    path("nouvelle/", views.claim_create, name="create"),
    path("<int:pk>/", views.claim_detail, name="detail"),
    path("<int:pk>/modifier/", views.claim_update, name="update"),
    path("<int:pk>/supprimer/", views.claim_delete, name="delete"),
    path("<int:pk>/depenses/", views.line_add, name="line_add"),
    path("<int:pk>/depenses/<int:line_pk>/supprimer/", views.line_delete, name="line_delete"),
    re_path(
        r"^(?P<pk>\d+)/(?P<action>soumettre|rouvrir|valider|refuser|rembourser|abandonner)/$",
        views.claim_action,
        name="action",
    ),
]
