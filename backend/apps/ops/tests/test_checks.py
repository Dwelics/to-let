"""Possible duplicate homes (apps/ops/checks.py): staff-only, distances never coordinates."""

from __future__ import annotations

import pytest
from django.contrib.gis.geos import Point

from apps.listings.models import Bhk
from apps.listings.tests.factories import make_home
from apps.ops.checks import DUPLICATE_RADIUS_M, possible_duplicate_homes

pytestmark = pytest.mark.django_db

PIN = Point(77.6387, 12.9116, srid=4326)


def east(metres: float) -> Point:
    """A point `metres` east of PIN (1 degree of longitude here is about 108.5 km)."""
    return Point(PIN.x + metres / 108_500, PIN.y, srid=4326)


def ids(home) -> list[int]:
    return [other.pk for other in possible_duplicate_homes(home)]


def test_the_same_bhk_close_by_is_flagged_nearest_first():
    home = make_home(location=PIN)
    far = make_home(location=east(12))
    near = make_home(location=east(4))

    found = list(possible_duplicate_homes(home))

    assert [h.pk for h in found] == [near.pk, far.pk]
    assert found[0].distance.m == pytest.approx(4, abs=0.5)


def test_other_bhk_farther_away_or_another_known_floor_is_not_flagged():
    home = make_home(location=PIN, floor_number=1)
    make_home(location=east(3), bhk=Bhk.BHK2)  # another BHK
    make_home(location=east(DUPLICATE_RADIUS_M + 5))  # too far
    make_home(location=east(2), floor_number=2)  # another portion of the same house
    unknown_floor = make_home(location=east(2))  # floor not known: can't rule it out

    assert ids(home) == [unknown_floor.pk]


def test_a_home_without_a_pin_has_no_duplicates():
    make_home(location=PIN)

    assert ids(make_home(location=None)) == []
