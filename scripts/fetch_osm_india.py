"""Fetch India's named places, state by state, from OpenStreetMap into the files `load_areas`
reads (D-69: To-Let for any place in India, not only Bengaluru).

Usage (repository root, host Python, internet):
    python scripts/fetch_osm_india.py
    python scripts/fetch_osm_india.py --answer saved.json   # reuse a saved Overpass answer
It writes backend/apps/geo/data/india/<state>.json, one file per state or union territory (each
small enough for the repository's 500 KB limit). Review the diff, then load them with
`docker compose exec web python manage.py load_areas` (every start loads a new file once).

What it takes (one Overpass request, the rules of scripts/fetch_osm_localities.py, ADR-0005):
every node tagged place=city|town|suburb|quarter|neighbourhood with a name, in each state of India
(admin_level 4 inside relation 304716): its English name, its Kannada name and old or other
English names (Bombay, Madras, Gurgaon) as search names, a PIN code when the node has one, and its
point. Villages are left out (about 178,000 nodes): Bengaluru's are in bengaluru-areas.json, and
elsewhere a person types the town, the pincode, or uses the phone's place. Places already in
bengaluru-areas.json are not repeated.

The data is (c) OpenStreetMap contributors, under the ODbL 1.0 (backend/apps/geo/data/README.md).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "backend" / "apps" / "geo" / "data"
TARGET = DATA / "india"
BENGALURU = DATA / "bengaluru-areas.json"
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
USER_AGENT = "ToLet-fetch-osm-india/1.0 (one-off list of India's places)"
INDIA = 304716  # OSM relation: the Republic of India
KINDS = ("city", "town", "suburb", "quarter", "neighbourhood")
COLUMNS = [
    "slug", "name", "name_kn", "kind", "pincode", "district",
    "lon", "lat", "osm", "state", "aliases",
]  # fmt: skip
PER_FILE = 2_500  # places in one file (about 300 KB; the repository takes files up to 500 KB)


# Cities known by two names: either finds the place (OSM keeps one; old_name is not always set).
OTHER_NAMES = {
    "gurgaon": ["Gurugram"], "gurugram": ["Gurgaon"], "prayagraj": ["Allahabad"],
    "allahabad": ["Prayagraj"], "vadodara": ["Baroda"], "varanasi": ["Benares", "Banaras"],
    "thiruvananthapuram": ["Trivandrum"], "kozhikode": ["Calicut"], "puducherry": ["Pondicherry"],
    "guwahati": ["Gauhati"], "shimla": ["Simla"], "mangaluru": ["Mangalore"],
    "mangalore": ["Mangaluru"], "belagavi": ["Belgaum"], "belgaum": ["Belagavi"],
    "hubballi": ["Hubli"], "hubli": ["Hubballi"], "kalaburagi": ["Gulbarga"],
    "shivamogga": ["Shimoga"], "ballari": ["Bellary"], "tumakuru": ["Tumkur"],
    "vijayapura": ["Bijapur"], "kanpur": ["Cawnpore"], "mumbai": ["Bombay"], "chennai": ["Madras"],
    "kolkata": ["Calcutta"], "bengaluru": ["Bangalore"], "mysuru": ["Mysore"], "pune": ["Poona"],
}  # fmt: skip


def query() -> str:
    places = f'["place"~"^({"|".join(KINDS)})$"]["name"]'
    return (
        "[out:json][timeout:900];"
        f"area({3_600_000_000 + INDIA})->.in;"
        'rel(area.in)["boundary"="administrative"]["admin_level"="4"];'
        # Each state's tags come first, then its places: the order says which state they are in.
        f"foreach->.st(.st out tags;.st map_to_area->.sa;node(area.sa){places};out body qt;);"
    )


def fetch() -> dict:
    body = urllib.parse.urlencode({"data": query()}).encode()
    errors = []
    for url in OVERPASS_URLS:  # fixed https URLs only, so no file: or custom schemes (S310)
        request = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=960) as response:  # noqa: S310
                return json.load(response)
        except (OSError, ValueError) as error:  # busy server, timeout or an HTML error page
            errors.append(f"{url}: {error}")
    raise SystemExit("Overpass did not answer:\n  " + "\n  ".join(errors))


def is_latin(text: str) -> bool:
    return all(ord(ch) < 0x0250 or not ch.isalpha() for ch in text)


def is_kannada(text: str) -> bool:
    return any(0x0C80 <= ord(ch) <= 0x0CFF for ch in text)


def slug_of(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


def pin_of(tags: dict) -> str:
    raw = tags.get("addr:postcode") or tags.get("postal_code") or ""
    digits = "".join(ch for ch in raw if ch.isdigit())
    return digits if len(digits) == 6 and digits[0] in "12345678" else ""


def english_name(tags: dict) -> str:
    for key in ("name:en", "name", "int_name"):
        value = (tags.get(key) or "").strip()
        if value and is_latin(value):
            return value[:80]
    return ""


def state_name(tags: dict) -> str:
    name = english_name(tags) or tags.get("name", "")
    return name.removeprefix("State of ").strip()


def build(answer: dict) -> dict[str, list[list]]:
    """{state: rows}: each place once (a node on a border goes to the first state)."""
    known = set()
    if BENGALURU.exists():  # Bengaluru's own list is more detailed: never twice
        known = {row[-1] for row in json.loads(BENGALURU.read_text(encoding="utf-8"))["areas"]}
    state, seen, slugs = "", set(), set()
    by_state: dict[str, list[list]] = {}
    for element in answer["elements"]:
        if element["type"] == "relation":
            state = state_name(element.get("tags", {}))
            continue
        if element["type"] != "node" or element["id"] in seen or f"n{element['id']}" in known:
            continue
        seen.add(element["id"])
        tags = element.get("tags", {})
        name = english_name(tags)
        if not name:
            continue
        name_kn = (tags.get("name:kn") or "").strip()
        if not name_kn and is_kannada(tags.get("name", "")):
            name_kn = tags["name"].strip()
        aliases = sorted(
            {
                (tags.get(key) or "").strip()[:80]
                for key in ("old_name", "alt_name", "official_name", "old_name:en", "alt_name:en")
                if tags.get(key) and is_latin(tags[key]) and tags[key].strip() != name
            }
            | set(OTHER_NAMES.get(name.casefold(), []) if tags["place"] in ("city", "town") else [])
            - {"", name}
        )
        pin = pin_of(tags)
        base = slug_of(name) or f"place-{element['id']}"
        slug = f"{base}-{slug_of(state)}" if state else base
        if slug in slugs:
            slug = (
                f"{slug}-{pin}"
                if pin and f"{slug}-{pin}" not in slugs
                else f"{slug}-{element['id']}"
            )
        slugs.add(slug)
        by_state.setdefault(state or "India", []).append(
            [
                slug,
                name,
                name_kn[:80],
                tags["place"],
                pin,
                "",
                round(element["lon"], 6),
                round(element["lat"], 6),
                f"n{element['id']}",
                state,
                aliases[:4],
            ]
        )
    for rows in by_state.values():
        rows.sort(key=lambda row: (row[1].casefold(), row[0]))
    return by_state


def write(by_state: dict[str, list[list]], answer: dict) -> None:
    TARGET.mkdir(parents=True, exist_ok=True)
    for old in TARGET.glob("*.json"):
        old.unlink()
    total = 0
    for state, rows in sorted(by_state.items()):
        # A big state goes into parts (kerala.json, kerala-2.json): each file under 500 KB.
        for n, start in enumerate(range(0, len(rows), PER_FILE), start=1):
            part = rows[start : start + PER_FILE]
            write_part(state, part, answer, "" if n == 1 else f"-{n}")
            total += len(part)
    print(f"{total} places in {len(list(TARGET.glob('*.json')))} files")


def write_part(state: str, rows: list[list], answer: dict, suffix: str) -> None:
    head = {
        "name": f"india-{slug_of(state)}{suffix}",
        "state": state,
        "attribution": "© OpenStreetMap contributors",
        "license": "ODbL-1.0",
        "license_url": "https://opendatacommons.org/licenses/odbl/1-0/",
        "copyright_url": "https://www.openstreetmap.org/copyright",
        "source": {
            "api": "Overpass API",
            "osm_base": answer.get("osm3s", {}).get("timestamp_osm_base"),
            "script": "scripts/fetch_osm_india.py",
        },
        "columns": COLUMNS,
    }
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2]
    compact = (",", ":")
    lines = ",\n".join(json.dumps(row, ensure_ascii=False, separators=compact) for row in rows)
    path = TARGET / f"{slug_of(state)}{suffix}.json"
    path.write_text(f'{text},\n "areas": [\n{lines}\n ]\n}}\n', encoding="utf-8", newline="\n")
    print(f"  {path.name}: {len(rows)} places, {path.stat().st_size // 1024} KB")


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
    write(build(answer), answer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
