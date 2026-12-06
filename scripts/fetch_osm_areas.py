"""Fetch Bengaluru's named areas (Urban and Rural districts) with their PIN codes from
OpenStreetMap into the file `load_areas` reads (D-68).

Usage (repository root, host Python, internet):
    python scripts/fetch_osm_areas.py
    python scripts/fetch_osm_areas.py --answer saved.json   # reuse a saved Overpass answer
It writes backend/apps/geo/data/bengaluru-areas.json. Review the diff, then load it with
`docker compose exec web python manage.py load_areas` (every start loads it once by itself).

What it takes (one Overpass request, the same rules as scripts/fetch_osm_localities.py, ADR-0005):
- every node tagged place=suburb|neighbourhood|quarter|town|village with a name, inside the
  Bengaluru Urban district (relation 2020589) or Bengaluru Rural, now named Bengaluru North in
  OSM (relation 2020588): its English and Kannada names and its point;
- the PIN-code boundaries (boundary=postal_code) over the two districts, only to give each
  place its PIN code (the place's point inside the boundary). The shapes are not kept.

The data is (c) OpenStreetMap contributors, under the ODbL 1.0 (backend/apps/geo/data/README.md).
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "backend" / "apps" / "geo" / "data" / "bengaluru-areas.json"
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
USER_AGENT = "ToLet-fetch-osm-areas/1.0 (one-off area and PIN code list download)"
# OSM relation ids of the two districts (an Overpass area id is 3600000000 + the relation id).
DISTRICTS = (("Bengaluru Urban", 2020589), ("Bengaluru Rural", 2020588))
KINDS = ("suburb", "neighbourhood", "quarter", "town", "village")
Coordinate = tuple[float, float]  # (longitude, latitude)


def query() -> str:
    places = f'["place"~"^({"|".join(KINDS)})$"]["name"]'
    parts = ["[out:json][timeout:300];"]
    for name, relation in DISTRICTS:
        parts.append(f"area({3_600_000_000 + relation})->.d;")
        # A marker before each district's places says which district they are in.
        parts.append(f'make marker district="{name}"; out;')
        parts.append(f"node(area.d){places}; out body qt;")
    parts.append('make marker part="pins"; out;')
    for _name, relation in DISTRICTS:
        parts.append(f"area({3_600_000_000 + relation})->.d;")
        parts.append('rel(area.d)["boundary"="postal_code"]; out geom qt;')
    return "".join(parts)


def fetch() -> dict:
    body = urllib.parse.urlencode({"data": query()}).encode()
    errors = []
    for url in OVERPASS_URLS:  # fixed https URLs only, so no file: or custom schemes (S310)
        request = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=330) as response:  # noqa: S310
                return json.load(response)
        except (OSError, ValueError) as error:  # busy server, timeout or an HTML error page
            errors.append(f"{url}: {error}")
    raise SystemExit("Overpass did not answer:\n  " + "\n  ".join(errors))


# --- PIN-code shapes --------------------------------------------------------------------------
def outer_rings(relation: dict) -> list[list[Coordinate]]:
    """The relation's outer ways joined into closed rings; [] when they don't close."""
    ways = [
        [(p["lon"], p["lat"]) for p in member.get("geometry") or []]
        for member in relation.get("members", [])
        if member["type"] == "way" and member.get("role") in ("outer", "")
    ]
    ways = [way for way in ways if len(way) >= 2]
    closed = []
    while ways:
        ring = ways.pop(0)
        while ring[0] != ring[-1]:
            index = next((i for i, way in enumerate(ways) if ring[-1] in (way[0], way[-1])), None)
            if index is None:
                return closed  # an open ring: keep the rings that did close
            way = ways.pop(index)
            ring.extend(way[1:] if way[0] == ring[-1] else list(reversed(way[:-1])))
        if len(ring) >= 4:
            closed.append(ring)
    return closed


def inside(point: Coordinate, ring: list[Coordinate]) -> bool:
    """Ray casting: is the point inside the closed ring?"""
    x, y = point
    hit = False
    for (x1, y1), (x2, y2) in itertools.pairwise(ring):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def pin_of(tags: dict) -> str:
    raw = tags.get("postal_code") or tags.get("addr:postcode") or tags.get("ref") or ""
    digits = "".join(ch for ch in raw if ch.isdigit())
    return digits if len(digits) == 6 else ""


# --- Names ------------------------------------------------------------------------------------
def is_latin(text: str) -> bool:
    return all(ord(ch) < 0x0250 or not ch.isalpha() for ch in text)


def is_kannada(text: str) -> bool:
    return any(0x0C80 <= ord(ch) <= 0x0CFF for ch in text)


def slug_of(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")


def names(tags: dict) -> tuple[str, str]:
    """(English name, Kannada name or "")."""
    name = tags.get("name", "").strip()
    english = name if is_latin(name) else (tags.get("name:en") or "").strip()
    kannada = (tags.get("name:kn") or "").strip() or (name if is_kannada(name) else "")
    return english, kannada


# --- The file ---------------------------------------------------------------------------------
def build(answer: dict) -> dict:
    district, part = None, "places"
    places, shapes = [], {}
    for element in answer["elements"]:
        if element["type"] == "marker":
            district = element["tags"].get("district", district)
            part = element["tags"].get("part", part)
            continue
        if part == "pins" and element["type"] == "relation":
            pin = pin_of(element.get("tags", {}))
            if pin and element["id"] not in shapes:
                rings = outer_rings(element)
                if rings:
                    shapes[element["id"]] = (pin, rings)
        elif element["type"] == "node":
            places.append((district, element))

    rows, seen_ids, slugs = [], set(), set()
    skipped = 0
    for district_name, node in places:
        if node["id"] in seen_ids:
            continue
        seen_ids.add(node["id"])
        english, kannada = names(node.get("tags", {}))
        if not english:
            skipped += 1  # no English name: nobody could type it in the search
            continue
        point = (round(node["lon"], 6), round(node["lat"], 6))
        pin = next(
            (pin for pin, rings in shapes.values() if any(inside(point, r) for r in rings)), ""
        )
        base = slug_of(english) or f"area-{node['id']}"
        slug = f"{base}-{pin}" if pin else base
        if slug in slugs:
            slug = f"{slug}-{node['id']}"
        slugs.add(slug)
        rows.append(
            [
                slug,
                english,
                kannada,
                node["tags"]["place"],
                pin,
                district_name,
                point[0],
                point[1],
                f"n{node['id']}",
            ]
        )
    rows.sort(key=lambda row: (row[1].casefold(), row[4]))
    print(
        f"{len(rows)} areas ({sum(1 for r in rows if r[4])} with a PIN code, "
        f"{len({r[4] for r in rows if r[4]})} PIN codes), {skipped} without an English name skipped"
    )
    return {
        "name": "bengaluru-areas",
        "attribution": "© OpenStreetMap contributors",
        "license": "ODbL-1.0",
        "license_url": "https://opendatacommons.org/licenses/odbl/1-0/",
        "copyright_url": "https://www.openstreetmap.org/copyright",
        "source": {
            "api": "Overpass API",
            "osm_base": answer.get("osm3s", {}).get("timestamp_osm_base"),
            "script": "scripts/fetch_osm_areas.py",
            "districts": dict(DISTRICTS),
        },
        "columns": ["slug", "name", "name_kn", "kind", "pincode", "district", "lon", "lat", "osm"],
        "areas": rows,
    }


def dump(data: dict) -> str:
    head = {key: value for key, value in data.items() if key != "areas"}
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2]  # drop the closing "\n}"
    lines = ",\n  ".join(json.dumps(row, ensure_ascii=False) for row in data["areas"])
    return f'{text},\n "areas": [\n  {lines}\n ]\n}}\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--answer", type=Path, help="build from a saved Overpass JSON answer")
    parser.add_argument("--save", type=Path, help="also keep Overpass's answer in this file")
    args = parser.parse_args()
    if args.answer:
        answer = json.loads(args.answer.read_text(encoding="utf-8"))
    else:
        answer = fetch()
        if args.save:
            args.save.write_text(json.dumps(answer), encoding="utf-8")
    data = build(answer)
    TARGET.write_text(dump(data), encoding="utf-8", newline="\n")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
