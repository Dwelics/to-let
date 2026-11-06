"""Media on the listing page of the ops console (read-only).

Uploads and deletions go through apps/media/pipeline.py (they also delete the files in storage),
so the admin can't add, edit or delete media. Originals, To-Let board photos and our team's
voice notes open only through a logged link (apps/ops/console.py: the view is in the audit log,
P3-I07, P3-I14). The camera's GPS point is never shown, only its distance to the map pin.
"""

from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from apps.media import pipeline
from apps.media.models import ListingMedia, MediaKind


class ListingMediaInline(admin.TabularInline):
    model = ListingMedia
    extra = 0
    can_delete = False
    ordering = ("position", "pk")
    fields = (
        "preview",
        "kind",
        "room",
        "room_number",
        "status",
        "failure_code",
        "flags",
        "similar",
        "captured_at",
        "gps_check",
        "uploaded_by",
        "uploaded_at",
    )
    readonly_fields = fields

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    @admin.display(description="Preview")
    def preview(self, media: ListingMedia) -> str:
        original = _private_link(media, "original", "original")
        if media.kind == MediaKind.VOICE_NOTE:
            # Our teammate's words about the home: listened to on purpose (logged), P3-I14.
            seconds = f" ({media.duration_seconds:.0f} s)" if media.duration_seconds else ""
            return format_html(
                "{} · {}", _private_link(media, "voice", f"listen{seconds}"), original
            )
        if not media.is_public_kind:
            # The board shows the owner's number: no thumbnail; open it on purpose (logged).
            return format_html("{} · {}", _private_link(media, "board", "board photo"), original)
        urls = pipeline.view_urls(media)
        if not urls:
            return original
        return format_html(
            '<a href="{}" target="_blank" rel="noopener"><img src="{}" alt="" height="72"></a> {}',
            urls.get("clip") or urls["display"],
            urls["thumb"],
            original,
        )

    @admin.display(description="Same picture elsewhere")
    def similar(self, media: ListingMedia) -> str:
        matches = pipeline.similar_media(media).select_related("listing")[:3]
        return (
            format_html_join(
                ", ",
                '<a href="{}">{}</a> ({} bits)',
                (
                    (
                        reverse("admin:listings_listing_change", args=[m.listing_id]),
                        m.listing.public_id,
                        m.distance,
                    )
                    for m in matches
                ),
            )
            or "-"
        )

    @admin.display(description="Quality")
    def flags(self, media: ListingMedia) -> str:
        return ", ".join(media.quality_flags) or "-"

    @admin.display(description="GPS vs pin")
    def gps_check(self, media: ListingMedia) -> str:
        distance = pipeline.capture_distance_m(media)
        if distance is None:
            return "no GPS" if media.capture_gps is None else "no pin yet"
        return f"{distance:,.0f} m"


def _private_link(media: ListingMedia, what: str, text: str) -> str:
    """A link through the ops console's logged view (never a direct storage link)."""
    url = reverse("admin:listings_listing_media", args=[media.listing_id, media.public_id, what])
    return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', url, text)
