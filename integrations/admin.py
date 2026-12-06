from django.contrib import admin

from .models import ImportedEvent, Integration


@admin.register(Integration)
class IntegrationAdmin(admin.ModelAdmin):
    list_display = ["provider", "is_enabled", "account", "category", "last_synced_at"]
    readonly_fields = ["api_key_encrypted", "webhook_secret_encrypted", "updated_at"]


@admin.register(ImportedEvent)
class ImportedEventAdmin(admin.ModelAdmin):
    list_display = ["external_id", "integration", "amount", "created_at", "transaction"]
    list_filter = ["integration"]
    search_fields = ["external_id", "description"]
