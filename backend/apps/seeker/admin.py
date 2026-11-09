"""Back office (ops console) pages for what seekers leave (P4-I04, P4-I14). Read-only.

- Saved searches ("Tell me when one comes"): our team matches them by hand in the pilot (M10).
  Each row says what the seeker looks for, how many shown homes match it right now (a link to
  that search), and opens the person's page, where their phone is behind the logged "Show".
- Numbers seen: who saw which home's number, when (the daily limit and the "what happened?"
  follow-up, P4-I05). Never the number itself.
"""

from __future__ import annotations

from django.contrib import admin
from django.http import QueryDict
from django.urls import reverse
from django.utils.html import format_html

from apps.seeker.models import ContactReveal, SavedSearch
from apps.seeker.search import Search


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


def person_link(user) -> str:
    url = reverse("admin:accounts_user_change", args=[user.pk])
    return format_html('<a href="{}">{}</a>', url, user.username)


@admin.register(SavedSearch)
class SavedSearchAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "looks_for", "matches_now", "work_place", "person", "active")
    list_filter = ("listing_type", "bhk", ("stopped_at", admin.EmptyFieldListFilter))
    search_fields = ("public_id", "work_place")
    ordering = ("-created_at", "-pk")
    list_select_related = ("user", "locality")
    fields = (
        "public_id",
        "looks_for",
        "matches_now",
        "work_place",
        "person",
        "created_at",
        "stopped_at",
        "consent",
    )
    readonly_fields = fields

    @admin.display(description="Looks for")
    def looks_for(self, obj: SavedSearch) -> str:
        return Search.from_query(QueryDict(obj.query)).summary("en")

    @admin.display(description="Shown homes that match now")
    def matches_now(self, obj: SavedSearch) -> str:
        count = Search.from_query(QueryDict(obj.query)).homes().count()
        return format_html('<a href="/homes/?{}">{}</a>', obj.query, count)

    @admin.display(description="Person (phone behind Show)")
    def person(self, obj: SavedSearch) -> str:
        return person_link(obj.user)

    @admin.display(description="Active", boolean=True)
    def active(self, obj: SavedSearch) -> bool:
        return obj.is_active


@admin.register(ContactReveal)
class ContactRevealAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "home", "channel", "person")
    list_filter = ("channel", "day")
    search_fields = ("listing__public_id",)
    ordering = ("-created_at", "-pk")
    list_select_related = ("user", "listing")
    fields = ("home", "channel", "person", "day", "created_at")
    readonly_fields = fields

    @admin.display(description="Home")
    def home(self, obj: ContactReveal) -> str:
        url = reverse("admin:listings_listing_change", args=[obj.listing_id])
        return format_html('<a href="{}">{}</a>', url, obj.listing.public_id)

    @admin.display(description="Person (phone behind Show)")
    def person(self, obj: ContactReveal) -> str:
        return person_link(obj.user)
