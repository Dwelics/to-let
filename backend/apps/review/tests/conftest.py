"""Fixtures for the review screen's tests (P3-I11). TEST DATA ONLY."""

from __future__ import annotations

import pytest
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.cache import cache

from apps.listings.tests.factories import make_locality
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN, REVIEWER
from apps.ops.tests.factories import make_staff
from apps.review.tests.helpers import client_for, sent_home


@pytest.fixture(autouse=True)
def _fresh_counters():
    cache.clear()  # rate limits and wrong-password counts live in the cache
    yield
    cache.clear()


@pytest.fixture
def area():
    """HSR Sector 2 with a shape around HSR_POINT (test data)."""
    box = Polygon.from_bbox((77.63, 12.90, 77.65, 12.92))
    return make_locality(
        name="HSR Sector 2", slug="hsr-sector-2", boundary=MultiPolygon(box, srid=4326)
    )


@pytest.fixture
def team():
    return make_staff(FIELD_TEAM, first_name="Priya")


@pytest.fixture
def reviewer():
    return make_staff(REVIEWER, first_name="Asha")


@pytest.fixture
def admin():
    return make_staff(OPS_ADMIN, first_name="Ravi")


@pytest.fixture
def api(reviewer):
    return client_for(reviewer)


@pytest.fixture
def sent(area, team):
    return sent_home(area, team)
