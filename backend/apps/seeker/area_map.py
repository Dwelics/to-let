"""The area on a home's page: a small drawing of the layout, the home's sector and a ~360 m circle
(P4-I01). Drawn on the server as an inline SVG: no map tiles, no script, no request to anyone
else, so it costs nothing and leaks nothing.

Only public data goes in (ADR-0005): the locality shapes (OpenStreetMap, ODbL: the page shows
the credit) and the home's masked `public_point`, never the pin. The circle is the cell centre
with PUBLIC_RADIUS_M, the same promise as everywhere: the home is somewhere inside it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from django.contrib.gis.geos import MultiPolygon, Point, Polygon

from apps.geo.masking import PUBLIC_RADIUS_M
from apps.listings.models import Home

METRES_PER_DEGREE_LAT = 110_574  # near Bengaluru's latitude; a drawing, not a survey
SIMPLIFY_DEGREES = 0.00005  # ~5 m: the outline keeps its shape with far fewer points
MARGIN_M = 80


@dataclass(frozen=True)
class AreaMap:
    view_box: str
    outer: str  # the layout's outline (path data)
    inner: str  # the home's sector, or "" when the home's area has no parent
    cx: int
    cy: int
    r: int


def _rings(shape: MultiPolygon | Polygon):
    polygons = shape if isinstance(shape, MultiPolygon) else [shape]
    for polygon in polygons:
        yield from polygon  # the outer ring, then any holes


def draw(home: Home) -> AreaMap | None:
    """The drawing, or None when there is nothing to draw (no masked point or no shape)."""
    point: Point | None = home.public_point
    locality = home.locality
    outer_area = locality.parent or locality
    if point is None or outer_area.boundary is None:
        return None
    outer = outer_area.boundary.simplify(SIMPLIFY_DEGREES, preserve_topology=True)
    inner = None
    if outer_area is not locality and locality.boundary is not None:
        inner = locality.boundary.simplify(SIMPLIFY_DEGREES, preserve_topology=True)

    min_x, min_y, max_x, max_y = outer.extent
    per_lng = METRES_PER_DEGREE_LAT * math.cos(math.radians((min_y + max_y) / 2))
    radius_lng = PUBLIC_RADIUS_M / per_lng
    radius_lat = PUBLIC_RADIUS_M / METRES_PER_DEGREE_LAT
    min_x, max_x = min(min_x, point.x - radius_lng), max(max_x, point.x + radius_lng)
    min_y, max_y = min(min_y, point.y - radius_lat), max(max_y, point.y + radius_lat)

    def xy(lng: float, lat: float) -> tuple[int, int]:
        """Metres from the top-left corner, north up."""
        x = round((lng - min_x) * per_lng)
        y = round((max_y - lat) * METRES_PER_DEGREE_LAT)
        return x + MARGIN_M, y + MARGIN_M

    def path(shape) -> str:
        parts = []
        for ring in _rings(shape):
            points = [xy(lng, lat) for lng, lat in ring.coords]
            parts.append("M" + " ".join(f"{x},{y}" for x, y in points) + "Z")
        return "".join(parts)

    width, height = xy(max_x, min_y)
    cx, cy = xy(point.x, point.y)
    return AreaMap(
        view_box=f"0 0 {width + MARGIN_M} {height + MARGIN_M}",
        outer=path(outer),
        inner=path(inner) if inner is not None else "",
        cx=cx,
        cy=cy,
        r=PUBLIC_RADIUS_M,
    )
