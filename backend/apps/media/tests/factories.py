"""Test helpers for media rows. TEST DATA ONLY: rows without files in storage."""

from __future__ import annotations

import itertools

from django.utils import timezone

from apps.listings.models import Listing, Source
from apps.media import rules
from apps.media.models import (
    RECORDED_KINDS,
    TEAM_KINDS,
    VOICE_KINDS,
    ListingMedia,
    MediaKind,
    MediaStatus,
    Room,
)
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

_sequence = itertools.count(1)
_CONTENT_TYPES = {
    MediaKind.CLIP: "video/mp4",
    MediaKind.VOICE_NOTE: "audio/webm",
    MediaKind.REVIEW_NOTE: "audio/webm",
}


def make_media(listing: Listing, *, kind: str = MediaKind.PHOTO, **fields) -> ListingMedia:
    """A media row; READY by default (with made-up results), unless a status is given."""
    n = next(_sequence)
    values: dict = {
        "listing": listing,
        "kind": kind,
        "room": "" if kind in TEAM_KINDS else Room.HALL,
        "position": n,
        "content_type": _CONTENT_TYPES.get(kind, "image/jpeg"),
        "size_bytes": 1000 + n,
        "status": MediaStatus.READY,
    }
    values.update(fields)
    if values["status"] == MediaStatus.READY:
        values.setdefault("sha256", f"{n:064x}")
        values.setdefault("processed_at", timezone.now())
        if kind not in VOICE_KINDS:  # a voice note has no picture
            values.setdefault("phash", n)
            values.setdefault("width", 1200)
            values.setdefault("height", 900)
        if kind in RECORDED_KINDS:
            values.setdefault("duration_seconds", 20.0)
    return ListingMedia.objects.create(**values)


def allow_media(listing: Listing) -> ConsentRecord | None:
    """The owner's active media consent for this listing: our team's photos may be shown
    (and count for `submit`) only with it."""
    if listing.lister_id is None:
        return None
    consent, _ = ConsentRecord.objects.get_or_create(
        lister_id=listing.lister_id,
        listing=listing,
        purpose=ConsentPurpose.MEDIA_CAPTURE,
        withdrawn_at=None,
        defaults={"method": ConsentMethod.VERBAL_PHONE, "notice_version": "test-v1"},
    )
    return consent


def add_required_media(listing: Listing) -> None:
    """The media `lifecycle.submit` asks for: the board photo (board listings) + N photos,
    with the owner's media consent."""
    allow_media(listing)
    if listing.source == Source.TO_LET_BOARD:
        make_media(listing, kind=MediaKind.BOARD_PHOTO)
    for _ in range(rules.MIN_READY_PHOTOS):
        make_media(listing)
