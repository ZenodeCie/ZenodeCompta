from django.urls import path

from . import views

urlpatterns = [
    path("operations/", views.TransactionListView.as_view(), name="transaction_list"),
    path("operations/nouvelle/", views.TransactionCreateView.as_view(), name="transaction_create"),
    path("operations/<int:pk>/", views.TransactionDetailView.as_view(), name="transaction_detail"),
    path(
        "operations/<int:pk>/modifier/",
        views.TransactionUpdateView.as_view(),
        name="transaction_update",
    ),
    path(
        "operations/<int:pk>/supprimer/",
        views.TransactionDeleteView.as_view(),
        name="transaction_delete",
    ),
    path(
        "operations/<int:pk>/pointer/",
        views.transaction_toggle_reconciled,
        name="transaction_toggle_reconciled",
    ),
    path("operations/<int:pk>/justificatifs/", views.receipt_upload, name="receipt_upload"),
    path("justificatifs/<int:pk>/", views.receipt_download, name="receipt_download"),
    path("justificatifs/<int:pk>/supprimer/", views.receipt_delete, name="receipt_delete"),
    path("comptes/", views.AccountListView.as_view(), name="account_list"),
    path("comptes/nouveau/", views.AccountCreateView.as_view(), name="account_create"),
    path("comptes/<int:pk>/", views.AccountDetailView.as_view(), name="account_detail"),
    path("comptes/<int:pk>/modifier/", views.AccountUpdateView.as_view(), name="account_update"),
    path("virements/", views.TransferListView.as_view(), name="transfer_list"),
    path("virements/nouveau/", views.TransferCreateView.as_view(), name="transfer_create"),
    path(
        "virements/<int:pk>/modifier/", views.TransferUpdateView.as_view(), name="transfer_update"
    ),
    path(
        "virements/<int:pk>/supprimer/", views.TransferDeleteView.as_view(), name="transfer_delete"
    ),
    path("categories/", views.CategoryListView.as_view(), name="category_list"),
    path("categories/nouvelle/", views.CategoryCreateView.as_view(), name="category_create"),
    path(
        "categories/<int:pk>/modifier/", views.CategoryUpdateView.as_view(), name="category_update"
    ),
    path("exercices/", views.FiscalYearListView.as_view(), name="fiscalyear_list"),
    path("exercices/nouveau/", views.FiscalYearCreateView.as_view(), name="fiscalyear_create"),
    path(
        "exercices/<int:pk>/modifier/",
        views.FiscalYearUpdateView.as_view(),
        name="fiscalyear_update",
    ),
    path(
        "exercices/<int:pk>/cloture/",
        views.fiscal_year_toggle_closed,
        name="fiscalyear_toggle_closed",
    ),
    path("paiements-reguliers/", views.RecurringPaymentListView.as_view(), name="recurring_list"),
    path(
        "paiements-reguliers/nouveau/",
        views.RecurringPaymentCreateView.as_view(),
        name="recurring_create",
    ),
    path(
        "paiements-reguliers/<int:pk>/modifier/",
        views.RecurringPaymentUpdateView.as_view(),
        name="recurring_update",
    ),
    path(
        "paiements-reguliers/<int:pk>/supprimer/",
        views.RecurringPaymentDeleteView.as_view(),
        name="recurring_delete",
    ),
    path(
        "paiements-reguliers/generer/",
        views.recurring_generate_due,
        name="recurring_generate_due",
    ),
    path(
        "paiements-reguliers/<int:pk>/generer/",
        views.recurring_generate_one,
        name="recurring_generate_one",
    ),
    path(
        "paiements-reguliers/<int:pk>/toggle/",
        views.recurring_toggle_active,
        name="recurring_toggle",
    ),
]
