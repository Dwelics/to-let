"""Test helpers that build valid objects with sensible defaults.

TEST DATA ONLY. Never use these to seed a real database. Plain functions on purpose:
factory_boy was skipped (last release Feb 2025; lists Django up to 5.1).
"""

from __future__ import annotations

import itertools

from django.contrib.gis.geos import Point
from django.utils import timezone

from apps.listings.models import (
    AvailabilityState,
    Bhk,
    ConfirmationSource,
    Home,
    HomeType,
    Lister,
    Listing,
    ListingType,
    Locality,
    PublicationState,
)
from apps.media.tests.factories import add_required_media

_sequence = itertools.count(1)

# Roughly HSR Layout, Bengaluru (longitude, latitude). Test data only.
HSR_POINT = Point(77.6387, 12.9116, srid=4326)

# States a listing can only be in after it was published once.
_ONCE_PUBLISHED = {PublicationState.PUBLISHED, PublicationState.PAUSED, PublicationState.EXPIRED}


def make_locality(**fields) -> Locality:
    n = next(_sequence)
    values = {"name": f"Test Locality {n}", "slug": f"test-locality-{n}"}
    values.update(fields)
    return Locality.objects.create(**values)


def make_home(**fields) -> Home:
    values = {"home_type": HomeType.HOUSE_PORTION, "bhk": Bhk.BHK1}
    values.update(fields)
    if "locality" not in values:
        values["locality"] = make_locality()
    return Home.objects.create(**values)


def make_lister(**fields) -> Lister:
    n = next(_sequence)
    values = {"display_name": f"Test Owner {n}", "phone": f"98{n:08d}"}
    values.update(fields)
    return Lister.objects.create(**values)


def make_listing(**fields) -> Listing:
    values = {"listing_type": ListingType.RENT, "rent_amount": 12000}
    values.update(fields)
    if "home" not in values:
        values["home"] = make_home()
    if "lister" not in values:
        values["lister"] = make_lister()
    return Listing.objects.create(**values)


def make_listing_in(publication_state: str, *, media: bool = True, **fields) -> Listing:
    """A complete listing already in `publication_state`: confirmed available just now, with a
    map pin and (unless media=False) the media `submit` needs (rows only, no files). Written
    straight to the database; real code changes states only through
    apps/listings/lifecycle.py."""
    now = timezone.now()
    values = {
        "publication_state": publication_state,
        "availability_state": AvailabilityState.AVAILABLE_NOW,
        "last_confirmed_at": now,
        "last_confirmed_source": ConfirmationSource.OWNER_CALL,
        "state_changed_at": now,
    }
    if publication_state in _ONCE_PUBLISHED:
        values["published_at"] = now
    if publication_state == PublicationState.CLOSED_RENTED:
        values["availability_state"] = AvailabilityState.RENTED
    if "home" not in fields:
        values["home"] = make_home(location=HSR_POINT)
    values.update(fields)
    listing = make_listing(**values)
    if media:
        add_required_media(listing)
    return listing
