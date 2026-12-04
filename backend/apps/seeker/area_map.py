"""The area on a home's page: a small drawing of the layout, the home's sector and a ~360 m circle
(P4-I01). Drawn on the server as an inline SVG: no map tiles, no script, no request to anyone
else, so it costs nothing and leaks nothing.

Only public data goes in (ADR-0005): the locality shapes (OpenStreetMap, ODbL: the page shows
the credit) and the home's masked `public_point`, never the pin. The circle is the cell centre
with PUBLIC_RADIUS_M, the same promise as everywhere: the home is somewhere inside it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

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


def metres_between(a: Point, b: Point) -> float:
    """A drawing's distance (an equirectangular sketch; fine across one neighbourhood)."""
    per_lng = METRES_PER_DEGREE_LAT * math.cos(math.radians((a.y + b.y) / 2))
    return math.hypot((a.x - b.x) * per_lng, (a.y - b.y) * METRES_PER_DEGREE_LAT)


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


# --- The search map (P4-I02, F2-03): the whole area, a circle with a count per cell ---------
LABEL_PX = 17  # the count's size on the narrowest phone (SC-11: at least 16 px)
NARROWEST_PX = 288  # a 320 px phone minus the page's 2rem margin


@dataclass(frozen=True)
class Spot:
    cx: int
    cy: int
    r: int
    href: str
    label: str
    label_y: int


@dataclass(frozen=True)
class PartLabel:
    """A part's short name on the drawing: a sector's number ("2")."""

    x: int
    y: int
    text: str


@dataclass(frozen=True)
class OverviewMap:
    view_box: str
    outer: str  # the area's outline
    parts: list[str]  # its parts (e.g. HSR's sectors)
    spots: list[Spot]
    font: int  # the labels' size in the drawing's units (metres)
    pad: int  # the label's half-height, for its background
    labels: list[PartLabel] = field(default_factory=list)
    chosen: str = ""  # the part a page is about (path data), drawn stronger


def short_name(name: str) -> str:
    """ "HSR Layout Sector 2" -> "2": the number a part's name ends with, or "" (no label)."""
    found = re.search(r"(\d+)\s*$", name)
    return found.group(1) if found else ""


def draw_overview(
    root, cells: list[tuple[Point, int, str, str]], chosen=None
) -> OverviewMap | None:
    """`root` = the area drawn (its outline and its parts' outlines); `cells` = (centre, radius
    in metres, link, words) for each circle; `chosen` = the part the page is about. Only public
    data (ADR-0005): shapes and masked points."""
    if root is None or root.boundary is None:
        return None
    outer = root.boundary.simplify(SIMPLIFY_DEGREES, preserve_topology=True)
    children = list(root.children.filter(is_active=True).exclude(boundary__isnull=True))
    parts = [
        child.boundary.simplify(SIMPLIFY_DEGREES, preserve_topology=True) for child in children
    ]
    min_x, min_y, max_x, max_y = outer.extent
    per_lng = METRES_PER_DEGREE_LAT * math.cos(math.radians((min_y + max_y) / 2))
    radius_lng = PUBLIC_RADIUS_M / per_lng
    radius_lat = PUBLIC_RADIUS_M / METRES_PER_DEGREE_LAT
    for point, radius, _href, _words in cells:
        grow = radius / PUBLIC_RADIUS_M
        min_x = min(min_x, point.x - radius_lng * grow)
        max_x = max(max_x, point.x + radius_lng * grow)
        min_y = min(min_y, point.y - radius_lat * grow)
        max_y = max(max_y, point.y + radius_lat * grow)

    def xy(lng: float, lat: float) -> tuple[int, int]:
        x = round((lng - min_x) * per_lng)
        y = round((max_y - lat) * METRES_PER_DEGREE_LAT)
        return x + MARGIN_M, y + MARGIN_M

    def path(shape) -> str:
        out = []
        for ring in _rings(shape):
            out.append("M" + " ".join(f"{x},{y}" for x, y in (xy(*c) for c in ring.coords)) + "Z")
        return "".join(out)

    width, height = xy(max_x, min_y)
    width, height = width + MARGIN_M, height + MARGIN_M
    # The drawing is as wide as the screen: a label of LABEL_PX on the narrowest phone.
    font = round(LABEL_PX * width / NARROWEST_PX)
    spots = []
    for point, radius, href, words in cells:
        cx, cy = xy(point.x, point.y)
        spots.append(Spot(cx, cy, radius, href, words, cy + round(font * 0.35)))
    labels = []
    for child, shape in zip(children, parts, strict=True):
        text = short_name(child.name)
        if not text:
            continue
        inside = shape.point_on_surface  # always inside the part, also for a bent shape
        x, y = xy(inside.x, inside.y)
        # A number under a circle's own words would only blur both: the circle wins.
        if any(math.hypot(x - s.cx, y - s.cy) < s.r + font for s in spots):
            continue
        labels.append(PartLabel(x, y + round(font * 0.35), text))
    chosen_path = ""
    if chosen is not None and chosen.pk != root.pk and chosen.boundary is not None:
        chosen_path = path(chosen.boundary.simplify(SIMPLIFY_DEGREES, preserve_topology=True))
    return OverviewMap(
        view_box=f"0 0 {width} {height}",
        outer=path(outer),
        parts=[path(part) for part in parts],
        spots=spots,
        font=font,
        pad=round(font * 0.8),
        labels=labels,
        chosen=chosen_path,
    )
