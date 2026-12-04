"""Ops console pages of their own: the review queue, verification checks, the audit log."""

from __future__ import annotations

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.timesince import timesince

from apps.core.models import AuditLog
from apps.listings.models import Listing, ListingType, PublicationState
from apps.media.completeness import missing_media
from apps.ops.models import PilotNumbers, ReviewQueueListing, VerificationRecord
from apps.ops.numbers import pilot_numbers

WAITING_STATES = (PublicationState.SUBMITTED, PublicationState.IN_REVIEW)


@admin.register(ReviewQueueListing)
class ReviewQueueAdmin(admin.ModelAdmin):
    """Listings waiting for a reviewer, the longest-waiting first. Each row opens the listing
    page, where the review buttons are. Read-only: nothing is edited here."""

    list_display = (
        "listing",
        "locality",
        "listing_type",
        "amount",
        "publication_state",
        "waiting",
        "media_check",
        "verification_level",
    )
    list_display_links = None
    list_filter = ("publication_state", "listing_type")
    ordering = ("state_changed_at", "pk")
    list_select_related = ("home__locality",)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(publication_state__in=WAITING_STATES)

    def has_view_permission(self, request, obj=None) -> bool:
        return request.user.has_perm("listings.review_listing")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    @admin.display(description="Listing")
    def listing(self, obj: Listing) -> str:
        url = reverse("admin:listings_listing_change", args=[obj.pk])
        return format_html('<a href="{}">{}</a>', url, obj.public_id)

    @admin.display(description="Locality", ordering="home__locality__name")
    def locality(self, obj: Listing) -> str:
        return str(obj.home.locality)

    @admin.display(description="Amount")
    def amount(self, obj: Listing) -> str:
        value = obj.rent_amount if obj.listing_type == ListingType.RENT else obj.lease_amount
        return f"₹{value:,}" if value else "-"

    @admin.display(description="Waiting", ordering="state_changed_at")
    def waiting(self, obj: Listing) -> str:
        return timesince(obj.state_changed_at, timezone.now()) if obj.state_changed_at else "-"

    @admin.display(description="Media")
    def media_check(self, obj: Listing) -> str:
        missing = missing_media(obj)
        return "ready" if not missing else "missing " + ", ".join(missing)


@admin.register(VerificationRecord)
class VerificationRecordAdmin(admin.ModelAdmin):
    """All checks, newest first. Append-only: new checks are recorded on the listing page
    (apps/ops/verification.py); nothing is edited or deleted here."""

    list_display = ("listing", "level", "result", "document_type", "checked_by", "checked_at")
    list_filter = ("level", "result")
    search_fields = ("listing__public_id",)
    ordering = ("-checked_at", "-pk")
    list_select_related = ("listing", "checked_by")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Who did what, and when: lifecycle actions, verification checks, staff views of phones,
    addresses and pins ("pii.view"), opened originals and board photos, ended app logins.
    Append-only (a database trigger); read-only here; ops admins only. Values of personal
    data are never stored in it, only field names."""

    list_display = (
        "created_at",
        "actor",
        "action",
        "target_type",
        "target_id",
        "details",
        "reason",
    )
    list_filter = ("action", "target_type")
    search_fields = ("action", "target_id", "actor__username")
    ordering = ("-created_at", "-pk")
    list_select_related = ("actor",)

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    @admin.display(description="Details")
    def details(self, obj: AuditLog) -> str:
        return "; ".join(f"{key}: {value}" for key, value in obj.changes.items()) or "-"


@admin.register(PilotNumbers)
class PilotNumbersAdmin(admin.ModelAdmin):
    """The pilot's numbers (P4-I10): one page, counted from the database (apps/ops/numbers.py)."""

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        context = {**self.admin_site.each_context(request), "n": pilot_numbers()}
        return TemplateResponse(request, "admin/ops/pilot_numbers.html", context)
