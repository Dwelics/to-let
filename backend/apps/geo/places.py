"""Public places around an area: metro stations, bus stops, hospitals, schools, shops, parks.

The data is OpenStreetMap's (ODbL: every page that shows it carries the credit), downloaded by
hand with scripts/fetch_osm_places.py into apps/geo/data/<area>-places.json and read here once
per process. It is a file, not a table: nothing to migrate or load, no query on a page, and a
refresh is a reviewed diff (apps/geo/data/README.md).

Only what a page shows is kept: a place's kind, name, point and locality. No phone number, no
address, no opening time: we have not checked these places and say so on the page.

Privacy (ADR-0005): distances are measured from a home's `public_point` (the middle of its
~500 m cell), never from the pin, so every home in a cell gets the same list. `nearest()` takes
plain numbers, so nothing here can reach the pin by mistake.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
METRES_PER_DEGREE_LAT = 110_574  # near Bengaluru's latitude; a list of places, not a survey

# The kinds a file may hold, in the order pages show them (scripts/fetch_osm_places.py).
KINDS = ("metro", "bus", "hospital", "clinic", "pharmacy", "school", "college", "grocery", "park",
         "bank", "food", "gym", "stay")  # fmt: skip
# On a home's page: the nearest of each of these, when it is within this many metres [E].
NEAR_KINDS = {
    "metro": 5000,
    "bus": 1500,
    "hospital": 2500,
    "pharmacy": 1500,
    "school": 2000,
    "grocery": 1500,
    "park": 1500,
}


@dataclass(frozen=True)
class Place:
    kind: str
    name: str
    name_kn: str
    lon: float
    lat: float
    locality: str | None  # the slug of the smallest locality that holds it, when one does

    def label(self, lang: str) -> str:
        """The Kannada name when OpenStreetMap has one; the name on the board otherwise."""
        return self.name_kn if lang == "kn" and self.name_kn else self.name


@cache
def all_places() -> tuple[Place, ...]:
    """Every place of the shipped files, by kind (the order of KINDS), then A to Z. A kind this
    code doesn't know is left out, so an older page never shows a kind without its words."""
    found: list[Place] = []
    for path in sorted(DATA_DIR.glob("*-places.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for row in data["places"]:
            values = dict(zip(data["columns"], row, strict=True))
            if values["kind"] in KINDS:
                found.append(
                    Place(
                        kind=values["kind"],
                        name=values["name"],
                        name_kn=values.get("name_kn") or "",
                        lon=float(values["lon"]),
                        lat=float(values["lat"]),
                        locality=values.get("locality"),
                    )
                )
    found.sort(key=lambda place: (KINDS.index(place.kind), place.name.casefold()))
    return tuple(found)


def metres(lon_a: float, lat_a: float, lon_b: float, lat_b: float) -> float:
    """A straight line on a flat sketch of the neighbourhood (fine within a few kilometres)."""
    per_lng = METRES_PER_DEGREE_LAT * math.cos(math.radians((lat_a + lat_b) / 2))
    return math.hypot((lon_a - lon_b) * per_lng, (lat_a - lat_b) * METRES_PER_DEGREE_LAT)


def nearest(
    lon: float, lat: float, limits: dict[str, int] | None = None
) -> list[tuple[Place, int]]:
    """The nearest place of each kind to a PUBLIC point, with its distance in metres; a kind
    whose nearest place is beyond its limit is left out. In the order of KINDS."""
    limits = NEAR_KINDS if limits is None else limits
    best: dict[str, tuple[Place, float]] = {}
    for place in all_places():
        if place.kind not in limits:
            continue
        distance = metres(lon, lat, place.lon, place.lat)
        if distance <= limits[place.kind] and (
            place.kind not in best or distance < best[place.kind][1]
        ):
            best[place.kind] = (place, distance)
    return [(best[kind][0], round(best[kind][1])) for kind in KINDS if kind in best]


def round_distance(distance_m: float) -> tuple[str, str]:
    """("m", "300") or ("km", "1.4"): rounded so that it reads as "about", never as a
    measurement. Under 950 m to the nearest 100 m (at least 100); from 950 m to 0.1 km. Halves
    go up, counted in whole hundreds of metres, so 950 m reads "1 km" (never "0.9 km")."""
    hundreds = (max(0, round(distance_m)) + 50) // 100
    if hundreds < 10:
        return "m", str(max(1, hundreds) * 100)
    km, tenth = divmod(hundreds, 10)
    return "km", f"{km}.{tenth}" if tenth else str(km)


def in_area(slugs: set[str] | None) -> dict[str, list[Place]]:
    """The places by kind, each list sorted by name. `slugs` = the localities to keep (an area
    and its parts); None keeps every place of the file. Metro stations are few and people
    travel to them, so every station is kept whatever the area."""
    found: dict[str, list[Place]] = {}
    for place in all_places():
        if slugs is None or place.kind == "metro" or place.locality in slugs:
            found.setdefault(place.kind, []).append(place)
    return {kind: found[kind] for kind in KINDS if kind in found}
