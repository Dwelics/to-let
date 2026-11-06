"""Fetch locality boundaries from OpenStreetMap into the GeoJSON file `load_localities` reads.

Usage (repository root, host Python, internet):
    python scripts/fetch_osm_localities.py
    python scripts/fetch_osm_localities.py --answer saved.json   # reuse a saved Overpass answer
It writes backend/apps/geo/data/hsr-layout.geojson. Review the diff, then load it with
`docker compose exec web python manage.py load_localities` (a dev-DB write: the person running
it decides).

The data is (c) OpenStreetMap contributors, under the ODbL 1.0 (backend/apps/geo/data/README.md).
Rules followed (checked 2026-11-05, ADR-0005):
- Read-only data comes from the Overpass API. The OSM editing API is "not for read-only purposes".
- One request per run, with a User-Agent that names this tool. Run it by hand when the areas
  change, never on a schedule.
- The geometry is copied unchanged (only reformatted), so our locality lookups stay plain
  geocoding under the OSMF Geocoding Guideline. A wrong boundary is fixed in OSM itself, then
  fetched again; never edited here.
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "backend" / "apps" / "geo" / "data"
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
USER_AGENT = "ToLet-fetch-osm-localities/1.0 (one-off locality boundary download)"
OSM_TAGS_KEPT = ("name", "name:kn", "alt_name", "place", "wikidata", "source")

# File name -> the OSM relations it holds: (relation id, our slug, our name, parent slug,
# extra search names). The OSM name, alt_name and Kannada name become search names too.
AREAS: dict[str, list[tuple[int, str, str, str | None, list[str]]]] = {
    "hsr-layout": [
        (17168010, "hsr-layout", "HSR Layout", None, ["HSR"]),
        (
            17168009,
            "hsr-layout-sector-1",
            "HSR Layout Sector 1",
            "hsr-layout",
            ["HSR Sector 1", "HSR 1st Sector"],
        ),
        (
            17168008,
            "hsr-layout-sector-2",
            "HSR Layout Sector 2",
            "hsr-layout",
            ["HSR Sector 2", "HSR 2nd Sector"],
        ),
        (
            17168007,
            "hsr-layout-sector-3",
            "HSR Layout Sector 3",
            "hsr-layout",
            ["HSR Sector 3", "HSR 3rd Sector"],
        ),
        (
            17168006,
            "hsr-layout-sector-4",
            "HSR Layout Sector 4",
            "hsr-layout",
            ["HSR Sector 4", "HSR 4th Sector"],
        ),
        (
            17168005,
            "hsr-layout-sector-5",
            "HSR Layout Sector 5",
            "hsr-layout",
            ["HSR Sector 5", "HSR 5th Sector"],
        ),
        (
            17168004,
            "hsr-layout-sector-6",
            "HSR Layout Sector 6",
            "hsr-layout",
            ["HSR Sector 6", "HSR 6th Sector"],
        ),
        (
            17168003,
            "hsr-layout-sector-7",
            "HSR Layout Sector 7",
            "hsr-layout",
            ["HSR Sector 7", "HSR 7th Sector"],
        ),
    ],
}

Coordinate = tuple[float, float]  # (longitude, latitude)


def fetch(relation_ids: list[int]) -> dict:
    query = (
        "[out:json][timeout:120];"
        f"relation(id:{','.join(str(n) for n in relation_ids)});"
        "out meta geom;"
    )
    body = urllib.parse.urlencode({"data": query}).encode()
    errors = []
    for url in OVERPASS_URLS:  # fixed https URLs only, so no file: or custom schemes (S310)
        request = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=150) as response:  # noqa: S310
                return json.load(response)
        except (OSError, ValueError) as error:  # busy server, timeout or an HTML error page
            errors.append(f"{url}: {error}")
    raise SystemExit("Overpass did not answer:\n  " + "\n  ".join(errors))


def rings(relation: dict) -> list[list[Coordinate]]:
    """Join the relation's outer ways into closed rings (a way may run in either direction)."""
    ways: list[list[Coordinate]] = []
    for member in relation["members"]:
        if member["type"] != "way":
            continue
        if member["role"] == "inner":
            raise SystemExit(f"relation {relation['id']}: inner rings (holes) are not supported")
        if member["role"] in ("outer", ""):
            ways.append([(point["lon"], point["lat"]) for point in member["geometry"]])
    if not ways:
        raise SystemExit(f"relation {relation['id']} has no outer ways")

    closed: list[list[Coordinate]] = []
    while ways:
        ring = ways.pop(0)
        while ring[0] != ring[-1]:
            way = ways.pop(next_way(ways, ring[-1], relation["id"]))
            ring.extend(way[1:] if way[0] == ring[-1] else reversed(way[:-1]))
        if len(ring) < 4:
            raise SystemExit(f"relation {relation['id']}: a ring needs at least 4 points")
        closed.append(counterclockwise(ring))
    return closed


def next_way(ways: list[list[Coordinate]], end: Coordinate, relation_id: int) -> int:
    """The index of a way that starts or ends where the ring so far ends."""
    for index, way in enumerate(ways):
        if end in (way[0], way[-1]):
            return index
    raise SystemExit(f"relation {relation_id}: its outer ways don't close a ring")


def counterclockwise(ring: list[Coordinate]) -> list[Coordinate]:
    """GeoJSON (RFC 7946 §3.1.6) wants outer rings counterclockwise; only the order changes."""
    twice_area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in itertools.pairwise(ring))
    return ring if twice_area > 0 else ring[::-1]


def feature(relation: dict, slug: str, name: str, parent: str | None, extra: list[str]) -> dict:
    tags = relation["tags"]
    aliases = [tags[key] for key in ("name", "alt_name", "name:kn") if tags.get(key)]
    aliases += [alias for alias in extra if alias not in aliases]
    label = next(
        ([m["lon"], m["lat"]] for m in relation["members"] if m.get("role") == "label"), None
    )
    return {
        "type": "Feature",
        "properties": {
            "slug": slug,
            "name": name,
            "parent": parent,
            "city": "Bengaluru",
            "aliases": [alias for alias in aliases if alias != name],
            "osm": {
                "type": "relation",
                "id": relation["id"],
                "version": relation["version"],
                "timestamp": relation["timestamp"],
                "label": label,
                "tags": {key: tags[key] for key in OSM_TAGS_KEPT if key in tags},
            },
        },
        "geometry": {
            "type": "MultiPolygon",
            "coordinates": [[[list(point) for point in ring]] for ring in rings(relation)],
        },
    }


def collection(area: str, answer: dict, spec: list) -> dict:
    by_id = {element["id"]: element for element in answer["elements"]}
    missing = [osm_id for osm_id, *_ in spec if osm_id not in by_id]
    if missing:
        raise SystemExit(f"Overpass did not return relations {missing}")
    return {
        "type": "FeatureCollection",
        "name": area,
        "attribution": "© OpenStreetMap contributors",
        "license": "ODbL-1.0",
        "license_url": "https://opendatacommons.org/licenses/odbl/1-0/",
        "copyright_url": "https://www.openstreetmap.org/copyright",
        "source": {
            "api": "Overpass API",
            # The state of the OSM database that answered (= when the data was taken).
            "osm_base": answer.get("osm3s", {}).get("timestamp_osm_base"),
            "script": "scripts/fetch_osm_localities.py",
        },
        "features": [feature(by_id[osm_id], *rest) for osm_id, *rest in spec],
    }


def dump(data: dict) -> str:
    text = json.dumps(data, ensure_ascii=False, indent=1)
    # One [longitude, latitude] pair per line keeps the file short and its diffs readable.
    return re.sub(r"\[\s+(-?[\d.]+),\s+(-?[\d.]+)\s+\]", r"[\1, \2]", text) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--answer",
        type=Path,
        help="build from a saved Overpass JSON answer instead of downloading again",
    )
    args = parser.parse_args()
    for area, spec in AREAS.items():
        if args.answer:
            answer = json.loads(args.answer.read_text(encoding="utf-8"))
        else:
            answer = fetch([osm_id for osm_id, *_ in spec])
        data = collection(area, answer, spec)
        path = DATA_DIR / f"{area}.geojson"
        path.write_text(dump(data), encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(ROOT)}: {len(data['features'])} localities")
    return 0


if __name__ == "__main__":
    sys.exit(main())
