"""The public geo queries use GiST indexes (P3-I06 acceptance: "EXPLAIN shows a GiST index").

3,000 published homes spread over Bengaluru, fresh statistics (ANALYZE), then the real plans.
"""

from __future__ import annotations

import random

import pytest
from django.contrib.gis.geos import Point, Polygon
from django.db import connection
from django.utils import timezone

from apps.geo.localities import locality_for_point
from apps.geo.masking import cell_centre
from apps.listings.models import (
    AvailabilityState,
    Bhk,
    ConfirmationSource,
    Home,
    HomeType,
    Listing,
    ListingType,
    Locality,
    PublicationState,
)
from apps.listings.tests.factories import make_lister, make_locality

pytestmark = pytest.mark.django_db

CENTRE = Point(*cell_centre(77.6387, 12.9116), srid=4326)
PUBLIC_POINT_INDEX = "home_public_point_gist"


@pytest.fixture
def city():
    """3,000 published, freshly confirmed listings at random pins over Bengaluru."""
    rng = random.Random(11)
    locality, lister, now = make_locality(), make_lister(), timezone.now()
    homes = Home.objects.bulk_create(
        Home(
            locality=locality,
            home_type=HomeType.HOUSE_PORTION,
            bhk=Bhk.BHK1,
            location=Point(rng.uniform(77.45, 77.80), rng.uniform(12.80, 13.15), srid=4326),
        )
        for _ in range(3000)
    )
    Listing.objects.bulk_create(
        Listing(
            home=home,
            lister=lister,
            listing_type=ListingType.RENT,
            rent_amount=12000,
            publication_state=PublicationState.PUBLISHED,
            availability_state=AvailabilityState.AVAILABLE_NOW,
            last_confirmed_at=now,
            last_confirmed_source=ConfirmationSource.OWNER_CALL,
            state_changed_at=now,
            published_at=now,
        )
        for home in homes
    )
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE listings_home")
        cursor.execute("ANALYZE listings_listing")


def plan(queryset) -> str:
    text = queryset.explain()
    print(f"\n{queryset.query}\n{text}")  # shown with `pytest -s` (for the session log)
    return text


def test_the_radius_search_uses_the_public_point_index(city):
    text = plan(Listing.objects.confirmed_available().near(CENTRE, 1000))

    assert PUBLIC_POINT_INDEX in text
    assert "public_point" in text
    assert "location" not in text  # the exact pin plays no part in public search


def test_the_drawn_area_search_uses_the_public_point_index(city):
    area = Polygon.from_bbox((77.63, 12.90, 77.65, 12.92))
    area.srid = 4326

    text = plan(Listing.objects.confirmed_available().inside(area))

    assert PUBLIC_POINT_INDEX in text
    assert "location" not in text


def test_the_point_to_locality_lookup_can_use_the_boundary_index(hsr):
    # Only 8 localities: PostgreSQL rightly prefers reading the table. Turning sequential
    # scans off for this transaction shows the index exists and fits the query.
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL enable_seqscan = off")
    point = Point(77.6414, 12.9091, srid=4326)

    text = plan(Locality.objects.filter(is_active=True, boundary__covers=point))

    assert "listings_locality_boundary" in text
    assert locality_for_point(point).slug == "hsr-layout-sector-3"
