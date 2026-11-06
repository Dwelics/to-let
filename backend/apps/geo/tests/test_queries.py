"""Public search by place (apps/geo/queries.py): it must use the masked point, never the pin.

The fixtures are chosen so that the exact pins and the public points give DIFFERENT answers:
if a query used `location`, these tests would fail.
"""

from __future__ import annotations

import pytest
from django.contrib.gis.geos import MultiPolygon, Point, Polygon

from apps.geo.masking import cell_centre
from apps.geo.queries import MAX_RADIUS_M, GeoQueryError
from apps.listings.models import Listing, PublicationState
from apps.listings.tests.factories import make_home, make_listing_in, make_locality

pytestmark = pytest.mark.django_db

# The search centre C = the centre of the cell holding the HSR test pin (77.6387, 12.9116).
C = Point(*cell_centre(77.6387, 12.9116), srid=4326)  # (77.64075, 12.91275)
# In C's cell, about 40 m from C: public point = C.
NEAR_PIN = Point(77.6410, 12.9130, srid=4326)
# In C's cell but at its north-east corner, about 340 m from C: public point = C.
CORNER_PIN = Point(77.64295, 12.91495, srid=4326)
# Just east of C's cell, about 250 m from C: public point = the next cell, about 488 m away.
EAST_PIN = Point(77.64305, 12.91275, srid=4326)


def box(west: float, south: float, east: float, north: float, srid: int | None = 4326):
    polygon = Polygon.from_bbox((west, south, east, north))
    polygon.srid = srid
    return polygon


def published_at(pin: Point | None, **home_fields) -> Listing:
    return make_listing_in(PublicationState.PUBLISHED, home=make_home(location=pin, **home_fields))


@pytest.fixture
def three():
    return {
        "near": published_at(NEAR_PIN),
        "corner": published_at(CORNER_PIN),
        "east": published_at(EAST_PIN),
    }


def ids(queryset) -> set[int]:
    return set(queryset.values_list("pk", flat=True))


def test_the_fixtures_really_separate_pin_and_public_point(three):
    assert three["corner"].home.public_point.equals_exact(C, tolerance=1e-9)
    assert C.distance(CORNER_PIN) > 0.0029  # degrees: the corner pin is far from C ...
    assert not three["east"].home.public_point.equals_exact(C, tolerance=1e-9)  # next cell


class TestNear:
    def test_it_uses_the_public_point(self, three):
        found = ids(Listing.objects.confirmed_available().near(C, 300))

        # By the exact pins this would be {near, east}: corner is 340 m away, east 250 m.
        assert found == {three["near"].pk, three["corner"].pk}

    def test_a_bigger_radius_reaches_the_next_cell(self, three):
        found = ids(Listing.objects.confirmed_available().near(C, 600))

        assert found == {three["near"].pk, three["corner"].pk, three["east"].pk}

    def test_only_listings_search_may_show_are_found(self, three):
        draft = make_listing_in(PublicationState.DRAFT, home=make_home(location=NEAR_PIN))
        paused = make_listing_in(PublicationState.PAUSED, home=make_home(location=NEAR_PIN))

        found = ids(Listing.objects.confirmed_available().near(C, 300))

        assert draft.pk not in found
        assert paused.pk not in found

    def test_homes_without_a_pin_are_never_found(self, three):
        no_pin = published_at(None)

        assert no_pin.pk not in ids(Listing.objects.near(C, MAX_RADIUS_M))

    @pytest.mark.parametrize("radius", [0, 0.5, -10, MAX_RADIUS_M + 1])
    def test_a_radius_out_of_range_is_refused(self, radius):
        with pytest.raises(GeoQueryError, match="radius"):
            Listing.objects.near(C, radius)


class TestInside:
    def test_it_uses_the_public_point(self, three):
        # A small box around the EAST pin only: by the exact pins, `east` would be inside.
        around_east_pin = box(77.6425, 12.9120, 77.6440, 12.9135)

        assert around_east_pin.covers(EAST_PIN)
        assert ids(Listing.objects.confirmed_available().inside(around_east_pin)) == set()

    def test_a_box_around_the_public_point_finds_the_whole_cell(self, three):
        around_c = box(C.x - 0.0005, C.y - 0.0005, C.x + 0.0005, C.y + 0.0005)

        # Neither of these exact pins is inside the box, but their public point is.
        assert not around_c.covers(CORNER_PIN)
        found = ids(Listing.objects.confirmed_available().inside(around_c))
        assert found == {three["near"].pk, three["corner"].pk}

    def test_a_multipolygon_works_too(self, three):
        area = MultiPolygon(box(C.x - 0.0005, C.y - 0.0005, C.x + 0.0005, C.y + 0.0005), srid=4326)

        assert len(ids(Listing.objects.inside(area))) == 2

    @pytest.mark.parametrize(
        ("area", "reason"),
        [
            (Point(77.64, 12.91, srid=4326), "polygon"),
            (box(77.6, 12.9, 77.7, 13.0, srid=None), "SRID 4326"),
            (
                Polygon(
                    (
                        (77.60, 12.90),
                        (77.61, 12.91),
                        (77.61, 12.90),
                        (77.60, 12.91),
                        (77.60, 12.90),
                    ),
                    srid=4326,
                ),
                "not a valid shape",
            ),
            (box(77.0, 12.0, 78.0, 13.0), "too big"),
        ],
        ids=["point", "no-srid", "bow-tie", "too-big"],
    )
    def test_bad_areas_are_refused(self, area, reason):
        with pytest.raises(GeoQueryError, match=reason):
            Listing.objects.inside(area)


class TestInLocality:
    def test_a_layout_includes_its_sectors(self, hsr):
        layout, sector_2 = hsr["hsr-layout"], hsr["hsr-layout-sector-2"]
        in_layout = published_at(None, locality=layout)
        in_sector = published_at(None, locality=sector_2)
        elsewhere = published_at(None)

        assert ids(Listing.objects.in_locality(layout)) == {in_layout.pk, in_sector.pk}
        assert ids(Listing.objects.in_locality(sector_2)) == {in_sector.pk}
        assert elsewhere.pk not in ids(Listing.objects.in_locality(layout))

    def test_deeper_levels_are_included(self, hsr):
        block = make_locality(parent=hsr["hsr-layout-sector-2"])
        deep = published_at(None, locality=block)

        assert deep.pk in ids(Listing.objects.in_locality(hsr["hsr-layout"]))


class TestNearestFirst:
    def test_it_sorts_by_the_public_distance(self, three):
        far = published_at(Point(77.6600, 12.9300, srid=4326))

        rows = list(Listing.objects.confirmed_available().nearest_first(C, "pk"))

        assert [row.pk for row in rows] == [
            three["near"].pk,  # same cell as C: 0 m (tie broken by pk)
            three["corner"].pk,  # same cell as C: 0 m, although its pin is 340 m away
            three["east"].pk,
            far.pk,
        ]
        assert rows[0].approx_distance.m == pytest.approx(0, abs=0.01)
        assert rows[2].approx_distance.m == pytest.approx(488, abs=3)

    def test_the_tie_break_comes_from_the_caller(self, three):
        rows = list(Listing.objects.nearest_first(C, "-pk"))

        assert [row.pk for row in rows[:2]] == [three["corner"].pk, three["near"].pk]


@pytest.mark.parametrize(
    ("point", "reason"),
    [
        (None, "search point is needed"),
        (Point(77.64, 12.91), "SRID 4326"),
        (Point(8643000.0, 1449000.0, srid=3857), "SRID 4326"),
        (Point(200.0, 12.91, srid=4326), "not on Earth"),
    ],
    ids=["none", "no-srid", "web-mercator", "off-earth"],
)
def test_bad_search_points_are_refused(point, reason):
    with pytest.raises(GeoQueryError, match=reason):
        Listing.objects.near(point, 1000)
    with pytest.raises(GeoQueryError, match=reason):
        Listing.objects.nearest_first(point)
