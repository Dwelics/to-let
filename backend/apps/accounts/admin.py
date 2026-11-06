"""Users in the ops console (P3-I07, ADR-0006).

- The phone is hidden until a staff member whose role allows it clicks "Show" (audited).
- The user's app logins are listed; "End all app logins" revokes them (audited).
- Only superusers can make someone a superuser, give single permissions or edit a superuser.
  Ops admins give roles by ticking groups (apps/ops/roles.py).
"""

from typing import ClassVar

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from apps.accounts.models import User
from apps.core.admin import PhoneAdminMixin
from apps.ops.console import (
    AppSessionInline,
    AppSessionsMixin,
    Sensitive,
    SensitiveFieldsMixin,
    masked_phone,
)

SUPERUSER_ONLY_FIELDS = ("is_superuser", "user_permissions")


@admin.register(User)
class ToLetUserAdmin(AppSessionsMixin, SensitiveFieldsMixin, PhoneAdminMixin, UserAdmin):
    sensitive_fields: ClassVar[dict[str, Sensitive]] = {
        "phone": Sensitive("accounts.view_user_phone", masked_phone),
    }
    list_display = (
        "username",
        "masked_phone",
        "preferred_language",
        "is_staff",
        "is_active",
        "date_joined",
    )
    readonly_fields = ("deleted_at",)
    fieldsets = (
        *UserAdmin.fieldsets,
        ("Phone and language", {"fields": ("phone", "preferred_language")}),
        ("Account deletion", {"fields": ("deleted_at",)}),
    )
    inlines = (AppSessionInline,)

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            fields += [name for name in SUPERUSER_ONLY_FIELDS if name not in fields]
        return fields

    def has_change_permission(self, request, obj=None) -> bool:
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)
