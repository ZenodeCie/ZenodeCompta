from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("rapports/", views.income_statement_view, name="income_statement"),
    path(
        "rapports/compte-de-resultat.csv", views.income_statement_csv, name="income_statement_csv"
    ),
    path("rapports/operations.csv", views.transactions_csv, name="transactions_csv"),
    path("rapports/statistiques/", views.stats_view, name="stats"),
    path("rapports/rapport.pdf", views.fiscal_report_pdf, name="fiscal_report_pdf"),
    path("rapports/sans-justificatif/", views.missing_receipts_view, name="missing_receipts"),
]
