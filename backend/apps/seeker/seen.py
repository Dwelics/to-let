"""How many people saw a home (D-68): the eye on the home, on Watch and on the owner's page.

A count per home per day (ListingViewDay), nothing about the person. One visitor counts once a
day for a home: their own browser keeps the homes it saw today in a small cookie ("seen", only
this site reads it, gone after two days). Link previews and robots are not people: a WhatsApp
preview, a search engine, a speed test (their User-Agent says so) do not count.
"""

from __future__ import annotations

import re
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.http import HttpRequest, HttpResponse
from django.utils import timezone

from apps.core.words import t
from apps.listings.models import Listing, ListingViewDay

SEEN_COOKIE = "seen"
SEEN_KEEP = 60  # homes remembered for today (a cookie stays small)
SEEN_AGE = timedelta(days=2)
NOT_PEOPLE = re.compile(
    r"bot|crawl|spider|slurp|preview|whatsapp|facebookexternalhit|telegram|skype|discord|"
    r"lighthouse|headless|python|curl|wget",
    re.IGNORECASE,
)


def _seen_today(request: HttpRequest, stamp: str) -> list[str]:
    day, _, ids = request.COOKIES.get(SEEN_COOKIE, "").partition(":")
    return [i for i in ids.split(".") if i] if day == stamp else []


def visit(request: HttpRequest, listing: Listing) -> str | None:
    """Count this visit once a day. Returns the cookie to keep (remember() sets it on the
    response), or None when nothing counted (seen today already, or not a person)."""
    agent = request.headers.get("User-Agent", "")
    if not agent or NOT_PEOPLE.search(agent):
        return None
    today = timezone.localdate()
    stamp = today.strftime("%Y%m%d")
    seen = _seen_today(request, stamp)
    if listing.public_id in seen:
        return None
    add_views(listing, today, 1)
    return f"{stamp}:{'.'.join([*seen, listing.public_id][-SEEN_KEEP:])}"


def remember(request: HttpRequest, response: HttpResponse, cookie: str | None) -> None:
    if cookie:
        response.set_cookie(
            SEEN_COOKIE,
            cookie,
            max_age=int(SEEN_AGE.total_seconds()),
            samesite="Lax",
            secure=request.is_secure(),
            httponly=True,
        )


def add_views(listing: Listing, day, n: int) -> None:
    updated = ListingViewDay.objects.filter(listing=listing, day=day).update(views=F("views") + n)
    if updated:
        return
    try:
        with transaction.atomic():
            ListingViewDay.objects.create(listing=listing, day=day, views=n)
    except IntegrityError:  # two visits at the same moment: the other made the row
        ListingViewDay.objects.filter(listing=listing, day=day).update(views=F("views") + n)


def views_of(listing_ids) -> dict[int, int]:
    """{listing id: views so far}, one query for a page of homes."""
    rows = (
        ListingViewDay.objects.filter(listing_id__in=list(listing_ids))
        .values("listing_id")
        .annotate(total=Sum("views"))
    )
    return {row["listing_id"]: row["total"] for row in rows}


def views_words(n: int, lang: str) -> str:
    return t("seen.one", lang) if n == 1 else t("seen.many", lang, n=n)
