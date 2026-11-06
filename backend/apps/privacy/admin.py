from django.contrib import admin

from apps.privacy.models import ConsentRecord


@admin.register(ConsentRecord)
class ConsentRecordAdmin(admin.ModelAdmin):
    list_display = ("id", "purpose", "subject", "method", "granted_at", "withdrawn_at")
    list_filter = ("purpose", "method")
    autocomplete_fields = ("user", "lister", "listing", "recorded_by")
    readonly_fields = ("created_at",)

    @admin.display(description="Given by")
    def subject(self, obj: ConsentRecord) -> str:
        return str(obj.lister or obj.user)

    def has_delete_permission(self, request, obj=None) -> bool:
        # Consent records are proof. Withdraw a consent instead of deleting it.
        return False
