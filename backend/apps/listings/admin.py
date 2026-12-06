"""Ops console for listings (P3-I07, ADR-0006).

- Phones, exact addresses and map pins are hidden until a staff member whose role allows it
  clicks "Show"; every "Show" is in the audit log (apps/ops/console.py).
- States are read-only here: the review panel's buttons call apps/listings/lifecycle.py,
  which checks the staff role and writes the history.
- What each role may do: apps/ops/roles.py.
"""

from datetime import timedelta
from typing import ClassVar

from django.conf import settings
from django.contrib import admin
from django.contrib.gis.admin import GISModelAdmin
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html_join

from apps.core import audit
from apps.core.admin import PhoneAdminMixin
from apps.listings.models import AvailabilityEvent, Home, Lister, Listing, Locality
from apps.media.admin import ListingMediaInline
from apps.ops.checks import possible_duplicate_homes
from apps.ops.console import (
    ListingConsoleMixin,
    Sensitive,
    SensitiveFieldsMixin,
    masked_address,
    masked_location,
    masked_phone,
)

LIFECYCLE_FIELDS = (
    "publication_state",
    "availability_state",
    "available_from",
    "occupied_until",
    "state_reason",
    "state_changed_at",
    "last_confirmed_at",
    "last_confirmed_source",
    "published_at",
)


@admin.register(Locality)
class LocalityAdmin(admin.ModelAdmin):
    """Boundaries are OpenStreetMap data: they change only through apps/geo/data and
    `manage.py load_localities`, never by hand here (ODbL, ADR-0005 §4)."""

    list_display = ("name", "slug", "city", "parent", "is_active")
    list_filter = ("city", "is_active")
    search_fields = ("name", "slug")
    prepopulated_fields: ClassVar[dict[str, tuple[str, ...]]] = {"slug": ("name",)}
    exclude = ("boundary",)
    readonly_fields = ("boundary_summary",)

    @admin.display(description="Boundary")
    def boundary_summary(self, obj: Locality) -> str:
        if obj.boundary is None:
            return "None. Shapes come from apps/geo/data (manage.py load_localities)."
        square_km = obj.boundary.transform(_UTM_43N, clone=True).area / 1_000_000
        return (
            f"{square_km:.2f} km², {obj.boundary.num_points} points. "
            "OpenStreetMap data (ODbL): change it in apps/geo/data, not here."
        )


# UTM zone 43N (EPSG:32643) covers Bengaluru; metres, for showing areas.
_UTM_43N = 32643


@admin.register(Home)
class HomeAdmin(SensitiveFieldsMixin, GISModelAdmin):
    sensitive_fields: ClassVar[dict[str, Sensitive]] = {
        "address": Sensitive("listings.view_home_address", masked_address),
        "location": Sensitive("listings.view_home_location", masked_location),
    }
    list_display = ("id", "locality", "home_type", "bhk", "floor_number", "created_at")
    list_filter = ("home_type", "bhk", "locality")
    list_select_related = ("locality",)
    search_fields = ("building_name", "locality__name")
    # public_point: computed by the database from the map pin (apps/geo/masking.py).
    readonly_fields = ("public_point", "possible_duplicates")

    @admin.display(description="Possible duplicates")
    def possible_duplicates(self, obj: Home) -> str:
        if obj.pk is None:
            return "-"
        homes = possible_duplicate_homes(obj)[:5]
        return (
            format_html_join(
                ", ",
                '<a href="{}">Home #{}</a> ({} m)',
                (
                    (reverse("admin:listings_home_change", args=[h.pk]), h.pk, round(h.distance.m))
                    for h in homes
                ),
            )
            or "None"
        )


@admin.register(Lister)
class ListerAdmin(SensitiveFieldsMixin, PhoneAdminMixin, admin.ModelAdmin):
    sensitive_fields: ClassVar[dict[str, Sensitive]] = {
        "phone": Sensitive("listings.view_lister_phone", masked_phone),
    }
    list_display = ("id", "display_name", "masked_phone", "preferred_language", "created_at")
    list_filter = ("preferred_language",)
    search_fields = ("display_name",)
    readonly_fields = ("created_by",)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


class AvailabilityEventInline(admin.TabularInline):
    """The listing's availability history. Read-only: the table is append-only."""

    model = AvailabilityEvent
    extra = 0
    can_delete = False
    fields = (
        "occurred_at",
        "kind",
        "source",
        "availability_state",
        "available_from",
        "occupied_until",
        "actor",
        "note",
    )
    readonly_fields = fields
    ordering = ("-occurred_at",)

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False


@admin.register(Listing)
class ListingAdmin(ListingConsoleMixin, admin.ModelAdmin):
    list_display = (
        "public_id",
        "locality",
        "listing_type",
        "rent_amount",
        "lease_amount",
        "lister_role",
        "publication_state",
        "availability_state",
        "last_confirmed_at",
    )
    list_filter = (
        "listing_type",
        "publication_state",
        "availability_state",
        "lister_role",
        "source",
    )
    list_select_related = ("home__locality",)
    search_fields = ("public_id",)
    autocomplete_fields = ("home", "lister")
    readonly_fields = (
        "public_id",
        *LIFECYCLE_FIELDS,
        "verification_level",  # changed only by apps/ops/verification.py
        "change_history",
        "created_by",
        "created_at",
        "updated_at",
    )
    inlines = (ListingMediaInline, AvailabilityEventInline)
    actions = ("make_premium", "end_premium")

    @admin.display(description="Locality", ordering="home__locality__name")
    def locality(self, obj: Listing) -> str:
        return str(obj.home.locality)

    # Premium (D-68): after the owner paid, a home is shown first and marked Featured.
    @admin.action(description="Premium: show first, marked Featured, for PREMIUM_DAYS days")
    def make_premium(self, request, queryset) -> None:
        until = timezone.now() + timedelta(days=settings.PREMIUM_DAYS)
        for listing in queryset:
            listing.featured_until = until
            listing.save(update_fields=["featured_until", "updated_at"])
            audit.record(
                actor=request.user,
                action="listing.premium",
                target=listing,
                changes={"featured_until": until.isoformat()},
            )
        self.message_user(request, f"{queryset.count()} home(s) Featured until {until:%d %b %Y}.")

    @admin.action(description="Premium: end it now")
    def end_premium(self, request, queryset) -> None:
        for listing in queryset.exclude(featured_until__isnull=True):
            listing.featured_until = None
            listing.save(update_fields=["featured_until", "updated_at"])
            audit.record(actor=request.user, action="listing.premium_end", target=listing)
        self.message_user(request, "Premium ended.")

    @admin.display(description="Change history (audit log)")
    def change_history(self, obj: Listing) -> str:
        if obj.pk is None:
            return "-"
        rows = audit.history_for(obj).select_related("actor")
        return (
            format_html_join(
                "\n",
                "<div>{} · {} · {} {}</div>",
                (
                    (
                        timezone.localtime(row.created_at).strftime("%d %b %Y %H:%M"),
                        row.action,
                        row.actor or "system",
                        row.reason,
                    )
                    for row in rows
                ),
            )
            or "-"
        )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
