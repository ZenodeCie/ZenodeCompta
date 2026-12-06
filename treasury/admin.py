from django.contrib import admin

from .models import (
    Account,
    Category,
    FiscalYear,
    Organization,
    Receipt,
    RecurringPayment,
    Transaction,
    Transfer,
)


@admin.register(RecurringPayment)
class RecurringPaymentAdmin(admin.ModelAdmin):
    list_display = [
        "label",
        "kind",
        "frequency",
        "amount",
        "next_date",
        "is_active",
        "account",
    ]
    list_filter = ["kind", "frequency", "is_active"]


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ["name", "is_configured", "configured_at"]


@admin.register(FiscalYear)
class FiscalYearAdmin(admin.ModelAdmin):
    list_display = ["label", "start_date", "end_date", "is_closed"]


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ["name", "type", "opening_balance", "opening_date", "is_active"]
    list_filter = ["type", "is_active"]


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "kind", "is_active"]
    list_filter = ["kind", "is_active"]


class ReceiptInline(admin.TabularInline):
    model = Receipt
    extra = 0


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ["date", "label", "account", "kind", "amount", "category", "reconciled"]
    list_filter = ["account", "kind", "category", "reconciled"]
    search_fields = ["label", "payee", "reference"]
    date_hierarchy = "date"
    inlines = [ReceiptInline]


@admin.register(Transfer)
class TransferAdmin(admin.ModelAdmin):
    list_display = ["date", "from_account", "to_account", "amount", "label"]
    date_hierarchy = "date"
