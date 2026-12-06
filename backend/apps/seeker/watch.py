"""Watch: homes as full-screen reels you swipe, at `/` (ADR-0010 D-53).

One reel per home a seeker may see (the same `Search` as the list, so the same choices and
order), 8 a page. Every fact comes from the home page's own helpers (apps/seeker/page.py): a
reel never says more than the page, never shows the exact pin, and the owner's number still
needs the phone code. Media: the home's walkthrough video, else its photos as a slow slideshow.
Two queries for a whole page: the public media and the owners' yes to calls and WhatsApp.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from django.utils import timezone

from apps.core.words import t
from apps.listings.models import Listing
from apps.media import rules
from apps.media.models import ListingMedia, MediaKind
from apps.seeker import page as home_words
from apps.seeker import seen
from apps.seeker.page import public_link

PER_PAGE = 8
SLIDES = 5  # photos in a slideshow (the CSS shows them in turn)


@dataclass
class Reel:
    public_id: str
    href: str
    url: str  # the home's full address (for sharing)
    label: str  # the reel's name for screen readers
    demo: bool
    price: tuple[str, str, str]  # before the amount, the amount, after it
    price_more: str | None
    facts: str
    move_in: tuple[str, str, str]
    trust: str
    trust_old: bool
    lister: str
    action: dict  # the main button: call (or WhatsApp, or Help) -> the phone code first
    share: str
    share_title: str
    saved: bool
    video: dict | None = None  # {"src", "poster", "mb"}
    slides: list[str] = field(default_factory=list)
    poster: str | None = None
    views: str = ""  # "120 views" (D-68), or "" before anyone saw it
    featured: bool = False  # Premium: marked Featured (D-68)


def _media(listings: list[Listing]) -> dict[int, tuple[ListingMedia | None, list[ListingMedia]]]:
    """Each home's first public clip and its public photos, in their order: one query."""
    found: dict[int, tuple[ListingMedia | None, list[ListingMedia]]] = {}
    for media in ListingMedia.objects.public().filter(listing__in=listings):
        clip, photos = found.get(media.listing_id, (None, []))
        if media.kind == MediaKind.CLIP:
            clip = clip or media
        else:
            photos.append(media)
        found[media.listing_id] = (clip, photos)
    return found


def clip_megabytes(clip: ListingMedia) -> int:
    """At most how many MB the video costs on mobile data: its length at the public copy's
    highest rate (apps/media/rules.py), rounded up."""
    rate_kbit = int(rules.VIDEO_MAX_RATE.removesuffix("k"))
    seconds = clip.duration_seconds or 0
    return max(1, math.ceil(seconds * rate_kbit / 8 / 1024))


def reels(
    listings: list[Listing], lang: str, *, saved: set[str], site: str, now=None
) -> list[Reel]:
    now = now or timezone.now()
    media = _media(listings)
    yeses = home_words.channels_of(listings)
    counts = seen.views_of(listing.pk for listing in listings)
    found = []
    for listing in listings:
        home = listing.home
        clip, photos = media.get(listing.pk, (None, []))
        price, more = home_words.price_lines(listing, lang)
        trust, old, _explain = home_words.trust_words(listing, lang, now)
        lister, _call = home_words.lister_words(listing, lang)
        call, whatsapp = yeses.get(listing.pk, (False, False))
        action = home_words.contact_actions(listing, lang, call=call, whatsapp=whatsapp)[0]
        bhk = t(f"choice.bhk.{home.bhk}", lang)
        facts = [bhk]
        if listing.furnishing:
            facts.append(t(f"choice.furnishing.{listing.furnishing}", lang))
        facts.append(home_words.area_name(home.locality))
        href = f"/homes/{listing.public_id}/"
        title = home_words.share_title(listing, lang)
        move_in = home_words.move_in_line(listing, lang)
        slides = [link for m in photos[:SLIDES] if (link := public_link(m, "display"))]
        reel = Reel(
            public_id=listing.public_id,
            href=href,
            url=f"{site}{href}",
            label=title,
            demo=home_words.is_demo(listing),
            price=home_words.split_amount(price),
            price_more=more,
            facts=" · ".join(facts),
            move_in=home_words.split_amount(move_in),
            trust=trust,
            trust_old=old,
            lister=lister,
            action=action,
            share=home_words.share_href(title, f"{site}{href}", lang),
            share_title=title,
            saved=listing.public_id in saved,
            slides=slides,
            poster=slides[0] if slides else None,
            views=seen.views_words(counts[listing.pk], lang) if counts.get(listing.pk) else "",
            featured=listing.is_featured(now),
        )
        if clip is not None and (src := public_link(clip, "clip")):
            reel.video = {
                "src": src,
                "poster": public_link(clip, "thumb") or reel.poster,
                "mb": clip_megabytes(clip),
            }
        found.append(reel)
    return found
