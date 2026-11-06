"""Public search by place: radius, drawn area, locality, nearest first (ADR-0005).

Every filter, sort and distance here uses the masked `public_point`, never the exact pin.
That is the rule that keeps masking meaningful: a radius filter on the exact pin would tell an
attacker "inside / outside" for any circle they choose, and enough circles find the house
("oracle trilateration", USENIX Security 2024). With the masked point the answers only repeat
what the public point already shows.

A queryset class sets `public_point_path` and `locality_path` (see ListingQuerySet).
"""

from __future__ import annotations

from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.contrib.gis.measure import D
from django.db import models

# Biggest search radius [E]: enough for HSR and its neighbours, small enough to stay cheap.
MAX_RADIUS_M = 20_000
# Biggest drawn area [E]: its bounding box may span this many degrees (about 55 km).
MAX_AREA_SPAN_DEGREES = 0.5


class GeoQueryError(ValueError):
    """The search point, radius or area is not acceptable."""


class PublicGeoQuerySet(models.QuerySet):
    public_point_path: str = "public_point"
    locality_path: str = "locality"

    def near(self, point: Point, metres: float) -> PublicGeoQuerySet:
        """Rows whose public point is within `metres` of `point` (GiST-indexed ST_DWithin)."""
        _check_point(point)
        if not 1 <= metres <= MAX_RADIUS_M:
            raise GeoQueryError(f"The radius must be between 1 m and {MAX_RADIUS_M} m.")
        return self.filter(**{f"{self.public_point_path}__dwithin": (point, D(m=metres))})

    def inside(self, area: Polygon | MultiPolygon) -> PublicGeoQuerySet:
        """Rows whose public point lies in `area`, e.g. a shape drawn on the map (ST_CoveredBy;
        on the edge counts as inside)."""
        _check_area(area)
        return self.filter(**{f"{self.public_point_path}__coveredby": area})

    def in_locality(self, locality) -> PublicGeoQuerySet:
        """Rows in `locality` or any locality under it (HSR Layout includes its sectors).

        Uses the locality chosen for the home, not the shapes: it is public anyway, and it is
        right even when a public point falls just across a border."""
        ids, frontier = {locality.pk}, [locality.pk]
        while frontier:
            frontier = list(
                type(locality)
                .objects.filter(parent_id__in=frontier)
                .exclude(pk__in=ids)
                .values_list("pk", flat=True)
            )
            ids.update(frontier)
        return self.filter(**{f"{self.locality_path}__in": ids})

    def nearest_first(self, point: Point, *then: str) -> PublicGeoQuerySet:
        """Adds `approx_distance` (from the public point) and sorts by it. Homes in the same
        cell tie, so `then` gives the next sort keys, e.g. "-last_confirmed_at"."""
        _check_point(point)
        return self.annotate(approx_distance=Distance(self.public_point_path, point)).order_by(
            "approx_distance", *then
        )


def _check_point(point: Point) -> None:
    if not isinstance(point, Point) or point.empty:
        raise GeoQueryError("A search point is needed.")
    if point.srid != 4326:
        raise GeoQueryError("The search point must be longitude/latitude (SRID 4326).")
    if not (-180 <= point.x <= 180 and -90 <= point.y <= 90):
        raise GeoQueryError("The search point is not on Earth.")


def _check_area(area: Polygon | MultiPolygon) -> None:
    if not isinstance(area, Polygon | MultiPolygon) or area.empty:
        raise GeoQueryError("The area must be a polygon.")
    if area.srid != 4326:
        raise GeoQueryError("The area must be longitude/latitude (SRID 4326).")
    if not area.valid:
        raise GeoQueryError(f"The area is not a valid shape: {area.valid_reason}.")
    min_x, min_y, max_x, max_y = area.extent
    if max(max_x - min_x, max_y - min_y) > MAX_AREA_SPAN_DEGREES:
        raise GeoQueryError("The area is too big. Zoom in and draw a smaller one.")
