"""Is a listing's media enough to send it to review? Used by apps/listings/lifecycle.py (submit
and approve). Provisional until P2-D06 sets per-room rules for each home type [E]."""

from __future__ import annotations

from apps.listings.models import Listing, Source
from apps.media import rules
from apps.media.models import MediaKind


def missing_media_items(listing: Listing) -> list[dict]:
    """What media is still missing, as item codes for screens (copy deck `missing.*`; empty =
    enough): `{"code": "board_photo"}`, `{"code": "photos", "count": n}`. The board photo
    counts when ready; photos count only when they may be shown
    (`ListingMedia.objects.public()`: the owner's own, or our team's under the owner's active
    media consent)."""
    items: list[dict] = []
    board = listing.media.ready().filter(kind=MediaKind.BOARD_PHOTO)
    if listing.source == Source.TO_LET_BOARD and not board.exists():
        items.append({"code": "board_photo"})
    photos = listing.media.public().filter(kind=MediaKind.PHOTO).count()
    if photos < rules.MIN_READY_PHOTOS:
        items.append({"code": "photos", "count": rules.MIN_READY_PHOTOS - photos})
    return items


def describe(item: dict) -> str:
    """A media item in staff English (the ops console and error messages)."""
    if item["code"] == "board_photo":
        return "the To-Let board photo"
    count = item["count"]
    return f"{count} more photo{'s' if count > 1 else ''} of the home"


def missing_media(listing: Listing) -> list[str]:
    """What media is still missing, in staff English (empty = enough)."""
    return [describe(item) for item in missing_media_items(listing)]
