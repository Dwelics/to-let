"""The outbox in the ops console: read-only. Messages are queued by code and sent by the worker
(apps/outbox/service.py); nothing is added, changed or deleted here. The phone number is never
shown: it is read from the lister or the user at send time."""

from __future__ import annotations

from django.contrib import admin

from apps.outbox.models import OutboxMessage


@admin.register(OutboxMessage)
class OutboxMessageAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "template",
        "channel",
        "status",
        "attempts",
        "next_attempt_at",
        "sent_at",
        "last_error",
    )
    list_filter = ("status", "channel", "template")
    search_fields = ("idempotency_key", "template")
    ordering = ("-created_at", "-pk")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
