"""The automatic checks of a posted home (ADR-0011 D-64).

A home posted on the website is shown without a person when none of these finds a problem.
Any problem sends it to a person (the reviewer's "Homes to check"), with the reasons, and
nobody is told the home was refused: a person decides. Each check is a sign, never proof.

Problems (copy deck: review.problem.<code>):
- photo_elsewhere       a photo (or a frame of the video) is on another home: a copied home?
- number_on_many_homes  the owner's number is on 2+ other open homes: maybe a broker
- price_unusual         the rent is far below (bait?) or far above the area's usual for the size
- poster_checked        the poster has strikes: a person checks their posts first
- same_home_open        the same number already has an open home of this size in this area
- video_short           the video is very short: hard to see the home
- number_blocked        the owner's number belongs to a person blocked from posting
"""

from __future__ import annotations

import statistics

from apps.listings.models import CLOSED_PUBLICATION_STATES, Listing, PublicationState
from apps.media import pipeline
from apps.media.models import MediaKind
from apps.posting.models import Contributor, Post, Standing

OTHER_OPEN_HOMES = 2  # [E] the owner's number on this many other open homes: maybe a broker
PRICE_LOW = 0.5  # [E] below half the area's usual rent for the size: bait?
PRICE_HIGH = 2.5  # [E]
PRICE_SAMPLE = 5  # [E] homes needed before "usual" means anything
MIN_VIDEO_SECONDS = 8.0  # [E]

PROBLEMS = (
    "photo_elsewhere",
    "number_on_many_homes",
    "price_unusual",
    "poster_checked",
    "same_home_open",
    "video_short",
    "number_blocked",
)


def run(post: Post) -> list[str]:
    listing = post.listing
    found: list[str] = []
    if _photo_elsewhere(listing):
        found.append("photo_elsewhere")
    others = _other_open_homes(listing)
    if others.count() >= OTHER_OPEN_HOMES:
        found.append("number_on_many_homes")
    if _price_unusual(listing):
        found.append("price_unusual")
    if _poster_checked(post):
        found.append("poster_checked")
    if others.filter(home__locality=listing.home.locality, home__bhk=listing.home.bhk).exists():
        found.append("same_home_open")
    if _video_short(listing):
        found.append("video_short")
    if _number_blocked(listing):
        found.append("number_blocked")
    return found


def _photo_elsewhere(listing: Listing) -> bool:
    for media in listing.media.ready().filter(kind__in=(MediaKind.PHOTO, MediaKind.CLIP)):
        if pipeline.similar_media(media).exists():
            return True
    return False


def _other_open_homes(listing: Listing):
    if listing.lister_id is None:
        return Listing.objects.none()
    return (
        Listing.objects.filter(lister_id=listing.lister_id)
        .exclude(pk=listing.pk)
        .exclude(publication_state__in=CLOSED_PUBLICATION_STATES)
        .exclude(publication_state=PublicationState.DRAFT)
    )


def usual_rent(listing: Listing) -> int | None:
    """The middle rent of shown homes of this size in this area (or its parent area)."""
    home = listing.home
    shown = Listing.objects.filter(
        publication_state=PublicationState.PUBLISHED,
        listing_type=listing.listing_type,
        home__bhk=home.bhk,
        rent_amount__isnull=False,
    ).exclude(pk=listing.pk)
    for area in (home.locality, home.locality.parent):
        if area is None:
            continue
        rents = list(
            shown.filter(home__locality__in=[area, *area.children.all()]).values_list(
                "rent_amount", flat=True
            )[:500]
        )
        if len(rents) >= PRICE_SAMPLE:
            return int(statistics.median(rents))
    return None


def _price_unusual(listing: Listing) -> bool:
    if not listing.rent_amount:
        return False
    usual = usual_rent(listing)
    if usual is None:
        return False
    return not PRICE_LOW * usual <= listing.rent_amount <= PRICE_HIGH * usual


def _poster_checked(post: Post) -> bool:
    person = Contributor.objects.filter(user=post.poster).first()
    return person is not None and person.standing != Standing.GOOD


def _video_short(listing: Listing) -> bool:
    clip = listing.media.ready().filter(kind=MediaKind.CLIP).first()
    return (
        clip is not None
        and clip.duration_seconds is not None
        and float(clip.duration_seconds) < MIN_VIDEO_SECONDS
    )


def _number_blocked(listing: Listing) -> bool:
    lister = listing.lister
    if lister is None:
        return False
    return Contributor.objects.filter(
        phone_hash=lister.phone_hash, standing=Standing.BLOCKED
    ).exists()
