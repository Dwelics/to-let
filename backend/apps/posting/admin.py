"""Back office (ops console) for homes posted on the website (ADR-0011).

- Posted homes: read-only; who posted (the relation, the account), the owner's answer, the
  automatic checks' problems. Every change goes through apps/posting/service.py.
- Posters: strikes and standing. An ops admin may change the standing (for example unblock a
  person who wrote to us from Help) with a note on why; each change is audited.
"""

from __future__ import annotations

from django.contrib import admin
from django.utils.html import format_html

from apps.core import audit
from apps.posting.models import Contributor, Post


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    list_display = ("home", "relation", "created_at", "sent_at", "owner_answer", "problem_list")
    list_filter = ("relation", "owner_answer", "rewarded")
    search_fields = ("listing__public_id", "code")
    ordering = ("-created_at",)
    list_select_related = ("listing",)
    readonly_fields = (
        "home",
        "poster",
        "relation",
        "created_at",
        "place_by_phone",
        "sent_at",
        "code",
        "asked_at",
        "reminded_at",
        "owner_answer",
        "owner_answered_at",
        "owner_answered_via",
        "problem_list",
        "checked_at",
        "rewarded",
    )
    fields = readonly_fields

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    @admin.display(description="Home")
    def home(self, obj: Post) -> str:
        return format_html('<a href="/homes/{0}/">{0}</a>', obj.listing.public_id)

    @admin.display(description="Why a person checks it")
    def problem_list(self, obj: Post) -> str:
        return ", ".join(obj.problems) or "-"


@admin.register(Contributor)
class ContributorAdmin(admin.ModelAdmin):
    list_display = ("user", "standing", "strikes", "homes_shown", "extra_numbers", "updated_at")
    list_filter = ("standing",)
    search_fields = ("user__username",)
    ordering = ("-updated_at",)
    list_select_related = ("user",)
    readonly_fields = ("user", "homes_shown", "extra_numbers", "updated_at")
    fields = ("user", "standing", "strikes", "note", "homes_shown", "extra_numbers", "updated_at")

    def has_add_permission(self, request) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    def save_model(self, request, obj: Contributor, form, change: bool) -> None:
        super().save_model(request, obj, form, change)
        if change and form.changed_data:
            audit.record(
                actor=request.user,
                action="posting.standing",
                target=obj,
                changes={n: form.cleaned_data[n] for n in form.changed_data if n != "note"},
                note=obj.note,
            )
