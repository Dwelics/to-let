"""Fetch the public places around an area (metro, buses, hospitals, schools, shops, parks, PGs)
from OpenStreetMap into the JSON file the seeker website reads (apps/geo/places.py).

Usage (repository root, host Python, internet):
    python scripts/fetch_osm_places.py
    python scripts/fetch_osm_places.py --answer saved.json   # reuse a saved Overpass answer
It writes backend/apps/geo/data/hsr-layout-places.json. Review the diff, then commit it: the
pages read the file itself (no database table, nothing to load).

The data is (c) OpenStreetMap contributors, under the ODbL 1.0 (backend/apps/geo/data/README.md).
Rules followed (the same as scripts/fetch_osm_localities.py, ADR-0005):
- Read-only data comes from the Overpass API, one request per run, with a User-Agent that names
  this tool. Run it by hand when the area's data should be refreshed, never on a schedule.
- Only what a page shows is kept: the kind of place, its name (and Kannada name), its point and
  the locality it lies in. Never a phone number, a website, an address or an opening time:
  we don't vouch for them, and a PG's number belongs to the PG's own page, not ours.
- Places without a name are left out (a page can't say anything useful about them).
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "backend" / "apps" / "geo" / "data"
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
USER_AGENT = "ToLet-fetch-osm-places/1.0 (one-off download of public places near HSR Layout)"
# The area's localities file (scripts/fetch_osm_localities.py) and how far around it to look:
# 0.012 degrees is about 1.3 km, enough for the metro stations just outside the layout.
AREAS = {"hsr-layout": 0.012}
SAME_PLACE_M = 200  # two stops of the same name on both sides of a road = one stop

# Our kinds, in the order the pages show them. What is left out on purpose, because the tag is
# used for too many other things to show without checking (looked at on 2026-11-10): shops
# tagged "convenience" (couriers, stationery, petrol pumps), ATMs (one row per machine) and
# play schools.
KINDS = ("metro", "bus", "hospital", "clinic", "pharmacy", "school", "college", "grocery", "park",
         "bank", "food", "gym", "stay")  # fmt: skip
SELECTORS = (
    'nwr["railway"="station"]',
    'nwr["public_transport"="station"]',
    'node["highway"="bus_stop"]',
    'nwr["amenity"~"^(bus_station|hospital|clinic|pharmacy|school|college|bank|restaurant|cafe'
    '|fast_food)$"]',
    'nwr["shop"~"^(supermarket|greengrocer)$"]',
    'nwr["leisure"~"^(park|fitness_centre)$"]',
    'nwr["tourism"~"^(hostel|guest_house)$"]',
)
AMENITIES = {
    "hospital": "hospital", "clinic": "clinic", "pharmacy": "pharmacy", "school": "school",
    "college": "college", "bank": "bank", "restaurant": "food", "cafe": "food",
    "fast_food": "food",
}  # fmt: skip


def kind_of(tags: dict) -> str | None:
    """Our kind for an OSM element, or None. The first rule that matches wins."""
    amenity, shop, leisure = tags.get("amenity"), tags.get("shop"), tags.get("leisure")
    if tags.get("construction") or tags.get("proposed") or tags.get("disused"):
        return None
    metro = (
        tags.get("subway") == "yes"
        or tags.get("station") in ("subway", "light_rail")
        or "metro" in tags.get("network", "").lower()
    )
    if (tags.get("railway") == "station" or tags.get("public_transport") == "station") and metro:
        return "metro"
    if tags.get("highway") == "bus_stop" or amenity == "bus_station":
        return "bus"
    if amenity in AMENITIES:
        return AMENITIES[amenity]
    if shop in ("supermarket", "greengrocer"):
        return "grocery"
    if leisure == "park":
        return "park"
    if leisure == "fitness_centre":
        return "gym"
    if tags.get("tourism") in ("hostel", "guest_house"):
        return "stay"
    return None


def fetch(south: float, west: float, north: float, east: float) -> dict:
    box = f"({south:.4f},{west:.4f},{north:.4f},{east:.4f})"
    query = "[out:json][timeout:120];(" + "".join(f"{s}{box};" for s in SELECTORS)
    query += ");out center tags qt;"
    body = urllib.parse.urlencode({"data": query}).encode()
    errors = []
    for url in OVERPASS_URLS:  # fixed https URLs only, so no file: or custom schemes (S310)
        request = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=150) as response:  # noqa: S310
                answer = json.load(response)
                answer["_url"] = url
                return answer
        except (OSError, ValueError) as error:  # busy server, timeout or an HTML error page
            errors.append(f"{url}: {error}")
    raise SystemExit("Overpass did not answer:\n  " + "\n  ".join(errors))


def inside(lon: float, lat: float, ring: list[list[float]]) -> bool:
    """Ray casting: is the point inside the closed ring of [lon, lat] pairs?"""
    found = False
    for (x1, y1), (x2, y2) in itertools.pairwise(ring):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            found = not found
    return found


def locality_of(lon: float, lat: float, shapes: list[tuple[str, list]]) -> str | None:
    """The smallest locality that holds the point (a sector before the whole layout)."""
    for slug, polygons in shapes:
        if any(inside(lon, lat, polygon[0]) for polygon in polygons):
            return slug
    return None


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    per_lng = 110_574 * math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot((a[0] - b[0]) * per_lng, (a[1] - b[1]) * 110_574)


def places(answer: dict, shapes: list[tuple[str, list]]) -> list[list]:
    rows: list[list] = []
    for element in answer["elements"]:
        tags = element.get("tags", {})
        kind = kind_of(tags)
        name = " ".join((tags.get("name") or tags.get("name:en") or "").split())
        if kind is None or not name:
            continue
        point = element.get("center") or element
        lon, lat = round(point["lon"], 6), round(point["lat"], 6)
        if any(
            row[0] == kind and row[1].casefold() == name.casefold()
            and metres((row[3], row[4]), (lon, lat)) < SAME_PLACE_M
            for row in rows
        ):  # fmt: skip
            continue
        osm = f"{element['type'][0]}{element['id']}"
        rows.append([kind, name, tags.get("name:kn", ""), lon, lat,
                     locality_of(lon, lat, shapes), osm])  # fmt: skip
    rows.sort(key=lambda row: (KINDS.index(row[0]), row[1].casefold(), row[6]))
    return rows


def shapes_of(area: str) -> tuple[list[tuple[str, list]], tuple[float, float, float, float]]:
    data = json.loads((DATA_DIR / f"{area}.geojson").read_text(encoding="utf-8"))
    # Children first, so a point gets its sector rather than the whole layout.
    features = sorted(data["features"], key=lambda f: f["properties"]["parent"] is None)
    shapes = [(f["properties"]["slug"], f["geometry"]["coordinates"]) for f in features]
    lons = [p[0] for f in features for poly in f["geometry"]["coordinates"] for p in poly[0]]
    lats = [p[1] for f in features for poly in f["geometry"]["coordinates"] for p in poly[0]]
    return shapes, (min(lats), min(lons), max(lats), max(lons))


def dump(area: str, answer: dict, rows: list[list], box: tuple) -> str:
    head = {
        "name": f"{area}-places",
        "attribution": "© OpenStreetMap contributors",
        "license": "ODbL-1.0",
        "license_url": "https://opendatacommons.org/licenses/odbl/1-0/",
        "copyright_url": "https://www.openstreetmap.org/copyright",
        "source": {
            "api": "Overpass API",
            "url": answer.get("_url"),
            # The state of the OSM database that answered (= how old the data is).
            "osm_base": answer.get("osm3s", {}).get("timestamp_osm_base"),
            "script": "scripts/fetch_osm_places.py",
            "box": [round(v, 4) for v in box],
        },
        "kinds": list(KINDS),
        "columns": ["kind", "name", "name_kn", "lon", "lat", "locality", "osm"],
    }
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2]
    # One place per line keeps the file short and its diffs readable.
    lines = ",\n".join("  " + json.dumps(row, ensure_ascii=False) for row in rows)
    return f'{text},\n "places": [\n{lines}\n ]\n}}\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--answer", type=Path, help="build from a saved Overpass JSON answer")
    args = parser.parse_args()
    for area, margin in AREAS.items():
        shapes, (south, west, north, east) = shapes_of(area)
        box = (south - margin, west - margin, north + margin, east + margin)
        answer = json.loads(args.answer.read_text(encoding="utf-8")) if args.answer else fetch(*box)
        rows = places(answer, shapes)
        path = DATA_DIR / f"{area}-places.json"
        path.write_text(dump(area, answer, rows, box), encoding="utf-8", newline="\n")
        counts = {kind: sum(1 for row in rows if row[0] == kind) for kind in KINDS}
        print(f"wrote {path.relative_to(ROOT)}: {len(rows)} places {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
