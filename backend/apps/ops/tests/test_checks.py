"""Review signals (apps/ops/checks.py): possible duplicate homes (staff-only, distances never
coordinates) and a number that is "the owner" of other homes too (P4-I13)."""

from __future__ import annotations

import pytest
from django.contrib.gis.geos import Point

from apps.listings.models import Bhk, ListerRole, PublicationState
from apps.listings.tests.factories import make_home, make_lister, make_listing
from apps.ops.checks import DUPLICATE_RADIUS_M, other_homes_as_owner, possible_duplicate_homes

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


# --- The same number as "the owner" of other homes (plan §9.4, D-47) -------------------------


def test_other_homes_of_the_same_number_as_owner_are_counted_once_each():
    lister = make_lister()
    listing = make_listing(lister=lister)
    other = make_listing(lister=lister)  # another home, "owner"
    # The other home listed again later (the first one was rented): still one home.
    make_listing(
        lister=lister, home=other.home, publication_state=PublicationState.CLOSED_RENTED,
        availability_state="rented",
    )  # fmt: skip
    make_listing(lister=lister, publication_state=PublicationState.REMOVED)  # a third home

    assert other_homes_as_owner(listing) == 2


def test_this_home_brokers_caretakers_and_other_numbers_do_not_count():
    lister = make_lister()
    listing = make_listing(lister=lister)
    # This same home, listed before by the same number: not another home.
    make_listing(lister=lister, home=listing.home, publication_state=PublicationState.REJECTED)
    make_listing(lister=lister, lister_role=ListerRole.BROKER)  # brokers list many homes
    make_listing(lister=lister, lister_role=ListerRole.CARETAKER)
    make_listing()  # someone else's number

    assert other_homes_as_owner(listing) == 0


def test_a_broker_who_says_owner_elsewhere_is_counted():
    lister = make_lister()
    listing = make_listing(lister=lister, lister_role=ListerRole.BROKER, brokerage_amount=0)
    make_listing(lister=lister)  # the same number said "owner" for another home

    assert other_homes_as_owner(listing) == 1


def test_a_home_without_a_number_has_no_count():
    assert other_homes_as_owner(make_listing(lister=None)) == 0
