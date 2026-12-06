from django.contrib import admin

from .models import ClaimLine, ClaimPayment, ExpenseClaim


class ClaimLineInline(admin.TabularInline):
    model = ClaimLine
    extra = 0
    raw_id_fields = ["receipt", "transaction"]


class ClaimPaymentInline(admin.TabularInline):
    model = ClaimPayment
    extra = 0
    raw_id_fields = ["transaction"]
    readonly_fields = ["amount", "date", "transaction"]


@admin.register(ExpenseClaim)
class ExpenseClaimAdmin(admin.ModelAdmin):
    list_display = ["__str__", "requester", "requester_name", "status", "created_at"]
    list_filter = ["status"]
    inlines = [ClaimLineInline, ClaimPaymentInline]
