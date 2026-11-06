"""Location masking: apps/geo/masking.py and the generated column Home.public_point."""

from __future__ import annotations

import math
import random

import pytest
from django.contrib.gis.geos import Point
from django.db import DatabaseError, connection, transaction

from apps.geo.masking import CELL_DEGREES, PUBLIC_RADIUS_M, cell_centre
from apps.listings.models import Home, HomeType
from apps.listings.tests.factories import HSR_POINT, make_home, make_locality

EARTH_RADIUS_M = 6_371_008.8


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance between two (longitude, latitude) pairs."""
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def random_pins(count: int, seed: int) -> list[tuple[float, float]]:
    """Random pins over Bengaluru (77.45-77.80 E, 12.80-13.15 N), 7 decimals like a phone GPS."""
    rng = random.Random(seed)
    return [
        (round(rng.uniform(77.45, 77.80), 7), round(rng.uniform(12.80, 13.15), 7))
        for _ in range(count)
    ]


class TestCellCentre:
    def test_the_hsr_test_pin(self):
        assert cell_centre(77.6387, 12.9116) == pytest.approx((77.64075, 12.91275), abs=1e-12)

    def test_every_pin_in_a_cell_gets_the_same_public_point(self):
        west, south = 17253 * CELL_DEGREES, 2869 * CELL_DEGREES  # the cell of the test pin
        inset = 1e-7
        corners_and_middle = [
            (west + inset, south + inset),
            (west + CELL_DEGREES - inset, south + inset),
            (west + inset, south + CELL_DEGREES - inset),
            (west + CELL_DEGREES - inset, south + CELL_DEGREES - inset),
            (west + CELL_DEGREES / 2, south + CELL_DEGREES / 2),
        ]

        assert len({cell_centre(*pin) for pin in corners_and_middle}) == 1

    def test_the_public_point_is_the_middle_of_its_cell(self):
        for pin in random_pins(500, seed=1):
            lon, lat = cell_centre(*pin)
            assert abs(lon - pin[0]) <= CELL_DEGREES / 2 + 1e-12
            assert abs(lat - pin[1]) <= CELL_DEGREES / 2 + 1e-12
            assert (math.floor(pin[0] / CELL_DEGREES) + 0.5) * CELL_DEGREES == pytest.approx(lon)
            assert (math.floor(pin[1] / CELL_DEGREES) + 0.5) * CELL_DEGREES == pytest.approx(lat)

    def test_the_next_cell_is_one_cell_away(self):
        here = cell_centre(77.6387, 12.9116)
        east = cell_centre(77.6387 + CELL_DEGREES, 12.9116)

        assert east[0] - here[0] == pytest.approx(CELL_DEGREES)
        assert 480 < metres(here, east) < 500  # about 488 m east-west at 12.9 N

    @pytest.mark.parametrize("latitude", [6.5, 12.9, 20.0, 28.6, 37.0])
    def test_every_pin_is_within_the_public_radius(self, latitude):
        south = math.floor(latitude / CELL_DEGREES) * CELL_DEGREES
        west = math.floor(77.6 / CELL_DEGREES) * CELL_DEGREES
        centre = cell_centre(west + 1e-9, south + 1e-9)
        corners = [(west + dx, south + dy) for dx in (0, CELL_DEGREES) for dy in (0, CELL_DEGREES)]

        farthest = max(metres(centre, corner) for corner in corners)

        assert farthest <= PUBLIC_RADIUS_M
        assert farthest > PUBLIC_RADIUS_M - 50  # and the radius is not far too generous


@pytest.mark.django_db
class TestGeneratedColumn:
    def test_saving_a_pin_sets_the_public_point_at_once(self):
        home = make_home(location=HSR_POINT)

        # No refresh_from_db(): Django reads the computed value back with RETURNING.
        assert (home.public_point.x, home.public_point.y) == pytest.approx(
            cell_centre(HSR_POINT.x, HSR_POINT.y), abs=1e-9
        )
        assert home.public_point.srid == 4326

    def test_no_pin_means_no_public_point(self):
        home = make_home(location=None)

        assert home.public_point is None
        home.refresh_from_db()
        assert home.public_point is None

    def test_moving_the_pin_moves_the_public_point(self):
        home = make_home(location=HSR_POINT)
        before = home.public_point

        home.location = Point(77.6501, 12.9202, srid=4326)
        home.save()

        assert home.public_point != before
        assert (home.public_point.x, home.public_point.y) == pytest.approx(
            cell_centre(77.6501, 12.9202), abs=1e-9
        )

    def test_queryset_updates_and_raw_sql_are_covered_too(self):
        home = make_home(location=HSR_POINT)

        Home.objects.filter(pk=home.pk).update(location=Point(77.6501, 12.9202, srid=4326))
        home.refresh_from_db()
        assert (home.public_point.x, home.public_point.y) == pytest.approx(
            cell_centre(77.6501, 12.9202), abs=1e-9
        )

        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE listings_home"
                " SET location = ST_GeogFromText('SRID=4326;POINT(77.62 12.93)') WHERE id = %s",
                [home.pk],
            )
        home.refresh_from_db()
        assert (home.public_point.x, home.public_point.y) == pytest.approx(
            cell_centre(77.62, 12.93), abs=1e-9
        )

    def test_nobody_can_write_the_public_point(self):
        home = make_home(location=HSR_POINT)
        masked = home.public_point

        home.public_point = HSR_POINT  # Django leaves generated fields out of its UPDATE
        home.save()
        home.refresh_from_db()
        assert home.public_point == masked

        # raises() first (outermost): the failed statement must roll back its savepoint
        # inside atomic() before the error is caught.
        with (
            pytest.raises(DatabaseError, match="can only be updated to DEFAULT"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                "UPDATE listings_home SET public_point = location WHERE id = %s", [home.pk]
            )

    def test_the_database_and_python_agree_on_random_pins(self):
        locality = make_locality()
        pins = random_pins(400, seed=2)
        Home.objects.bulk_create(
            Home(
                locality=locality,
                home_type=HomeType.HOUSE_PORTION,
                bhk="1bhk",
                location=Point(*p, srid=4326),
            )
            for p in pins
        )

        rows = Home.objects.filter(locality=locality).values_list("location", "public_point")

        assert len(rows) == len(pins)
        for location, public in rows:
            assert (public.x, public.y) == pytest.approx(
                cell_centre(location.x, location.y), abs=1e-9
            )

    def test_the_public_point_never_equals_the_pin_and_never_changes(self):
        locality = make_locality()
        for pin in random_pins(200, seed=3):
            home = Home.objects.create(
                locality=locality,
                home_type=HomeType.HOUSE_PORTION,
                bhk="1bhk",
                location=Point(*pin, srid=4326),
            )
            first = home.public_point

            assert first != home.location
            home.save()  # saved again (e.g. another field edited): same public point
            home.refresh_from_db()
            assert home.public_point == first
