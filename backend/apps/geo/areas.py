"""Places people search for: all of India (D-69), and Bengaluru in detail (D-68).

The files (OpenStreetMap, ODbL; `load_areas` makes each row a Locality with a point, no drawn
boundary):
- apps/geo/data/bengaluru-areas.json (scripts/fetch_osm_areas.py): about 2,100 areas of
  Bengaluru Urban and Rural, each with its PIN code (India Post's boundaries) and Kannada name;
- apps/geo/data/india/<state>.json (scripts/fetch_osm_india.py): about 25,000 cities, towns,
  suburbs and neighbourhoods of every state, with the state's name, other English names
  (Bombay, Madras) and a PIN code when OpenStreetMap has one.

The localities drawn with a boundary (HSR Layout and its sectors, apps/geo/data/*.geojson) stay
as they are: an area of a file with one of their names AND its point inside their shape is the
same place, so it is not added twice; the drawn one takes the file's PIN code (and the Kannada
name, when the names are the same) if it has none. "Sector 1" elsewhere is another place.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.db import transaction

from apps.listings.models import Locality

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_FILE = DATA_DIR / "bengaluru-areas.json"
INDIA_DIR = DATA_DIR / "india"
COLUMNS = ["slug", "name", "name_kn", "kind", "pincode", "district", "lon", "lat", "osm"]
INDIA_COLUMNS = [*COLUMNS, "state", "aliases"]
# The order places are offered in when several match: the big, well-known ones first.
KIND_ORDER = {
    "city": 0,
    "town": 1,
    "suburb": 1,
    "": 1,
    "quarter": 2,
    "neighbourhood": 2,
    "village": 3,
}
# A point is in an area without a drawn boundary when that area's point is the nearest within
# this distance [E]: villages outside the city are 2-3 km apart.
NEAREST_AREA_M = 3_000
# Anywhere else in India (D-69) [E]: the nearest place within 50 km, then 150 km (deserts and
# mountains); farther than that is outside India.
FAR_AREA_M = (50_000, 150_000)
BATCH = 1_000


class AreaFileError(ValueError):
    """An areas file is missing or not what the fetch scripts write."""


@dataclass(frozen=True)
class AreaSpec:
    slug: str
    name: str
    name_kn: str
    kind: str
    pincode: str
    district: str
    lon: float
    lat: float
    state: str = ""
    aliases: tuple[str, ...] = ()


@dataclass
class AreaLoad:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    merged: list[str] = field(default_factory=list)  # given to a drawn locality of that name
    skipped_files: list[str] = field(default_factory=list)  # loaded before (--if-empty)


def default_files() -> list[Path]:
    """Bengaluru first (its drawn twins), then every state."""
    return [DATA_FILE, *sorted(INDIA_DIR.glob("*.json"))]


def read_areas(path: Path = DATA_FILE) -> list[AreaSpec]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AreaFileError(f"{path.name}: {error}") from error
    columns = data.get("columns")
    if columns not in (COLUMNS, INDIA_COLUMNS):
        raise AreaFileError(f"{path.name}: the columns are not {COLUMNS} (+ state, aliases)")
    specs = []
    for number, row in enumerate(data.get("areas", []), start=1):
        if len(row) != len(columns):
            raise AreaFileError(f"{path.name}: area {number} has {len(row)} values")
        values = dict(zip(columns, row, strict=True))
        slug, name, lon, lat = values["slug"], values["name"], values["lon"], values["lat"]
        if not slug or not name or not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise AreaFileError(f"{path.name}: area {number} ({slug or name}) is not complete")
        district = values["district"]
        state = values.get("state") or data.get("state") or ""
        if not state and district.startswith("Bengaluru"):
            state = "Karnataka"
        specs.append(
            AreaSpec(
                slug=slug[:80],
                name=name[:80],
                name_kn=(values["name_kn"] or "")[:80],
                kind=values["kind"],
                pincode=values["pincode"],
                district=district,
                lon=lon,
                lat=lat,
                state=state,
                aliases=tuple(a[:80] for a in values.get("aliases") or ()),
            )
        )
    if len({spec.slug for spec in specs}) != len(specs):
        raise AreaFileError(f"{path.name}: two areas share a slug")
    return specs


def _key(name: str) -> str:
    return " ".join(name.casefold().split())


def _values(spec: AreaSpec) -> dict:
    aliases = [*([spec.name_kn] if spec.name_kn else []), *spec.aliases]
    return {
        "name": spec.name,
        "name_kn": spec.name_kn,
        "kind": spec.kind,
        "pincode": spec.pincode,
        "district": spec.district,
        "state": spec.state,
        "city": "Bengaluru" if spec.district.startswith("Bengaluru") else "",
        "aliases": aliases,
    }


def file_loaded(specs: list[AreaSpec]) -> bool:
    """A file is in the database once any of its first places is (a drawn twin takes some)."""
    return Locality.objects.filter(slug__in=[spec.slug for spec in specs[:50]]).exists()


def load_areas(
    paths: list[Path] | Path | None = None, *, dry_run: bool = False, only_new: bool = False
) -> AreaLoad:
    """Create or update the files' places; safe to run again (it changes only what differs).
    `only_new`: skip a file whose places are in the database already (every start)."""
    if isinstance(paths, Path):
        paths = [paths]
    files = [(path, read_areas(path)) for path in (paths or default_files()) if path.exists()]
    result = AreaLoad()
    with transaction.atomic():
        drawn: dict[str, list[Locality]] = {}
        for locality in Locality.objects.exclude(boundary__isnull=True):
            for name in {_key(n) for n in (locality.name, *locality.aliases)}:
                drawn.setdefault(name, []).append(locality)
        for path, specs in files:
            if only_new and file_loaded(specs):
                result.skipped_files.append(path.name)
                continue
            _load(specs, drawn, result)
            _points_for_drawn(specs)  # fills only what a drawn area still lacks
        if dry_run:
            transaction.set_rollback(True)
    return result


def _load(specs: list[AreaSpec], drawn: dict[str, list[Locality]], result: AreaLoad) -> None:
    from apps.geo.geocoding import search_text_of  # it imports this module

    current: dict[str, Locality] = {}
    slugs = [spec.slug for spec in specs]
    for start in range(0, len(slugs), BATCH):
        for locality in Locality.objects.filter(slug__in=slugs[start : start + BATCH]):
            current[locality.slug] = locality
    new: list[Locality] = []
    for spec in specs:
        point = Point(spec.lon, spec.lat, srid=4326)
        twin = next(
            (loc for loc in drawn.get(_key(spec.name), []) if loc.boundary.covers(point)), None
        )
        if twin is not None:
            _merge(twin, spec)
            result.merged.append(spec.slug)
            continue
        values = _values(spec)
        locality = current.get(spec.slug)
        if locality is None:
            locality = Locality(slug=spec.slug, point=point, **values)
            locality.search_text = search_text_of(locality)
            new.append(locality)
            result.created.append(spec.slug)
            continue
        changed = [k for k, v in values.items() if getattr(locality, k) != v]
        if locality.point is None or locality.point.distance(point) > 1e-6:
            locality.point = point
            changed.append("point")
        if changed:
            for name in changed:
                if name != "point":
                    setattr(locality, name, values[name])
            locality.save(update_fields=[*changed, "updated_at"])
            result.updated.append(spec.slug)
        else:
            result.unchanged.append(spec.slug)
    Locality.objects.bulk_create(new, batch_size=BATCH)


def _merge(locality: Locality, spec: AreaSpec) -> None:
    """A drawn locality keeps its own name and shape; it takes what it lacks from the file."""
    changed = []
    same_name = _key(spec.name) == _key(locality.name)
    for name in ("name_kn", "pincode", "district", "state", "kind"):
        if name == "name_kn" and not same_name:
            continue  # "ಸೆಕ್ಟರ್ ೨" is not "HSR Layout Sector 2" in Kannada
        if not getattr(locality, name) and getattr(spec, name):
            setattr(locality, name, getattr(spec, name))
            changed.append(name)
    if changed:
        locality.save(update_fields=[*changed, "updated_at"])


def _points_for_drawn(specs: list[AreaSpec]) -> None:
    """Every drawn locality gets a point inside its shape, and the PIN code of the nearest
    area of the file when it has none (HSR Layout's sectors)."""
    for locality in Locality.objects.exclude(boundary__isnull=True):
        changed = []
        if locality.point is None:
            centre = locality.boundary.point_on_surface
            locality.point = Point(centre.x, centre.y, srid=4326)
            changed.append("point")
        if not locality.pincode and specs:
            here = locality.point
            nearest = min(specs, key=lambda s: (s.lon - here.x) ** 2 + (s.lat - here.y) ** 2)
            if nearest.pincode:
                locality.pincode = nearest.pincode
                changed.append("pincode")
        if not locality.kind:
            locality.kind = "neighbourhood" if locality.parent_id else "suburb"
            changed.append("kind")
        if not locality.district:
            locality.district = "Bengaluru Urban"
            changed.append("district")
        if not locality.state:
            locality.state = "Karnataka"
            changed.append("state")
        if changed:
            locality.save(update_fields=[*changed, "updated_at"])


def nearest_area(
    point: Point, metres: float = NEAREST_AREA_M, *, but_not: tuple[str, ...] = ()
) -> Locality | None:
    """The active area whose point is nearest to `point`, within `metres` (not of the kinds in
    `but_not`); or None."""
    found = Locality.objects.filter(is_active=True, point__dwithin=(point, D(m=metres)))
    if but_not:
        found = found.exclude(kind__in=but_not)
    return found.annotate(away=Distance("point", point)).order_by("away", "pk").first()


def area_for_point(point: Point) -> Locality | None:
    """A point's area without a drawn shape: a block, a suburb or a village nearby (not the
    middle of a whole city), else the nearest place anywhere in India (D-69); None outside."""
    near = nearest_area(point, NEAREST_AREA_M, but_not=("city",))
    if near is not None:
        return near
    for metres in FAR_AREA_M:
        far = nearest_area(point, metres)
        if far is not None:
            return far
    return None


def areas_loaded() -> bool:
    """True once a file's areas are in the database (a Locality with a kind but no shape)."""
    return Locality.objects.filter(boundary__isnull=True).exclude(kind="").exists()
