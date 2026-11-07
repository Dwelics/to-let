"""Users in the ops console (P3-I07, ADR-0006).

- The phone is hidden until a staff member whose role allows it clicks "Show" (audited).
- The user's app logins are listed; "End all app logins" revokes them (audited).
- Only superusers can make someone a superuser, give single permissions or edit a superuser.
  Ops admins give roles by ticking groups (apps/ops/roles.py).
- Phone login locks (P3-I12): find one by typing the caller's number; "Unlock" is audited.
"""

from typing import ClassVar

from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import ValidationError

from apps.accounts import login_lock
from apps.accounts.models import LoginLock, User
from apps.core.admin import PhoneAdminMixin
from apps.core.models import PhoneHashMixin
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


@admin.register(LoginLock)
class LoginLockAdmin(admin.ModelAdmin):
    """Phones whose login stopped after too many wrong codes in a row (ADR-0003 §4).

    No numbers are stored here, only their keyed hash: type the caller's mobile number in the
    search box to find their row. "Unlock" lets the number get codes again (audited); the
    count then starts from zero. Rows are written only by the login itself.
    """

    list_display = ("__str__", "failures", "locked_at", "updated_at")
    list_filter = (("locked_at", admin.EmptyFieldListFilter),)
    search_fields = ("phone_hash",)  # shows the search box; the search itself is below
    search_help_text = "Type the person's mobile number, in any format."
    ordering = ("-locked_at", "-updated_at")
    actions = ("unlock",)

    def get_search_results(self, request, queryset, search_term):
        if not search_term.strip():
            return queryset, False
        try:
            phone_hash = PhoneHashMixin.hash_for(search_term)
        except ValidationError:
            return queryset.none(), False
        return queryset.filter(phone_hash=phone_hash), False

    @admin.action(description="Unlock the login of the selected numbers", permissions=("unlock",))
    def unlock(self, request, queryset):
        unlocked = login_lock.unlock(queryset, by=request.user)
        level = messages.SUCCESS if unlocked else messages.WARNING
        self.message_user(request, f"Unlocked {unlocked} number(s).", level)

    def has_unlock_permission(self, request) -> bool:
        return request.user.has_perm("accounts.unlock_phone_login")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False  # deleting would unlock without the audit row
