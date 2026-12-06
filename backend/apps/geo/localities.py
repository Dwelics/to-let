"""Locality boundaries: load them from OpenStreetMap files; find the locality of a point.

Files: apps/geo/data/*.geojson, written by scripts/fetch_osm_localities.py. The data is
(c) OpenStreetMap contributors, under the ODbL 1.0 (apps/geo/data/README.md, ADR-0005 §4):
- shapes are loaded unchanged. A wrong boundary is fixed in OSM, then fetched again;
- public maps and locality pages credit "© OpenStreetMap contributors" (P4-I01, P4-I11);
- the Locality table holds OSM data: if we publish it, we share it under the ODbL too.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from django.contrib.gis.db.models.functions import Area
from django.contrib.gis.gdal import GDALException
from django.contrib.gis.geos import GEOSException, GEOSGeometry, MultiPolygon, Point, Polygon
from django.contrib.gis.measure import D
from django.db import transaction

from apps.core import audit
from apps.geo.areas import area_for_point
from apps.listings.models import Home, Locality

DATA_DIR = Path(__file__).resolve().parent / "data"

# How far outside its locality's shape a map pin may be [E]. The OSM shapes follow BDA maps,
# and a house on a border road can fall a few metres on the other side.
PIN_TOLERANCE_M = 50

# Roughly India (longitude 68-98 E, latitude 6-38 N). A shape outside it is a mistake, most
# often longitude and latitude swapped.
_INDIA = (68.0, 6.0, 98.0, 38.0)
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# "A sector lies inside its layout", allowing for rounding: 1e-6 degrees is about 0.1 m.
_COVER_TOLERANCE_DEGREES = 1e-6


class LocalityFileError(ValueError):
    """The locality data can't be loaded. Nothing was saved."""


@dataclass(frozen=True)
class LocalitySpec:
    slug: str
    name: str
    parent: str | None
    city: str
    aliases: tuple[str, ...]
    boundary: MultiPolygon
    source: str


@dataclass
class LoadResult:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)


def default_files() -> list[Path]:
    return sorted(DATA_DIR.glob("*.geojson"))


def read_locality_file(path: Path) -> list[LocalitySpec]:
    """Parse and check one GeoJSON file. Raises LocalityFileError with the reason."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise LocalityFileError(f"{path.name}: not a readable JSON file ({error})") from error
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        raise LocalityFileError(f"{path.name}: must be a GeoJSON FeatureCollection")
    if "OpenStreetMap" not in str(data.get("attribution")) or data.get("license") != "ODbL-1.0":
        raise LocalityFileError(
            f"{path.name}: must carry the OpenStreetMap attribution and the ODbL-1.0 licence"
        )
    osm_base = (data.get("source") or {}).get("osm_base", "unknown date")
    source = f"{path.name} (OpenStreetMap data of {osm_base})"
    features = data.get("features")
    if not isinstance(features, list) or not features:
        raise LocalityFileError(f"{path.name}: has no localities")
    return [_spec(path.name, n, feature, source) for n, feature in enumerate(features, start=1)]


def load_localities(paths: list[Path] | None = None, *, dry_run: bool = False) -> LoadResult:
    """Create or update the localities in `paths` (default: every file in apps/geo/data).

    All or nothing: any problem raises LocalityFileError and saves nothing. Matched by slug;
    never deletes a locality (homes point to it). `is_active` is left as staff set it.
    """
    by_slug: dict[str, LocalitySpec] = {}
    for path in paths or default_files():
        for spec in read_locality_file(path):
            if spec.slug in by_slug:
                raise LocalityFileError(f"{spec.slug} is defined twice")
            by_slug[spec.slug] = spec

    result = LoadResult()
    with transaction.atomic():
        for spec in _parents_first(by_slug):
            _save(spec, _parent_of(spec), result)
        if dry_run:
            transaction.set_rollback(True)
    return result


def locality_for_point(point: Point) -> Locality | None:
    """The most specific active locality whose shape holds `point` (a sector before its
    layout); else a block, suburb or village within 3 km (Bengaluru's areas are points, D-68);
    else the nearest place anywhere in India (D-69); else None (outside India). Uses the GiST
    indexes on `boundary` and `point`."""
    drawn = (
        Locality.objects.filter(is_active=True, boundary__covers=point)
        .annotate(boundary_area=Area("boundary"))
        .order_by("boundary_area", "pk")
        .first()
    )
    return drawn or area_for_point(point)


def pin_problem(home: Home) -> str | None:
    """Why the home's map pin doesn't fit its locality, or None. Skipped when the pin, the
    locality or its shape is not known yet."""
    if home.location is None or home.locality_id is None:
        return None
    locality = home.locality
    if locality.boundary is None:
        return None
    if Locality.objects.filter(
        pk=locality.pk, boundary__dwithin=(home.location, D(m=PIN_TOLERANCE_M))
    ).exists():
        return None
    found = locality_for_point(home.location)
    where = f"it is in {found.name}" if found else "it is outside every locality we know"
    return f"The map pin is outside {locality.name} ({where}). Move the pin or change the locality."


# --- Helpers ------------------------------------------------------------------------------------


def _spec(file_name: str, number: int, feature, source: str) -> LocalitySpec:
    properties = feature.get("properties") if isinstance(feature, dict) else None
    properties = properties if isinstance(properties, dict) else {}
    slug = properties.get("slug")
    if not isinstance(slug, str) or len(slug) > 80 or not _SLUG.match(slug):
        raise LocalityFileError(f"{file_name} feature {number}: bad slug {slug!r}")
    where = f"{file_name} {slug}"
    name, city = properties.get("name"), properties.get("city", "Bengaluru")
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 80:
        raise LocalityFileError(f"{where}: needs a name of 1-80 characters")
    if not isinstance(city, str) or not 0 < len(city.strip()) <= 40:
        raise LocalityFileError(f"{where}: needs a city of 1-40 characters")
    parent = properties.get("parent")
    if parent is not None and (not isinstance(parent, str) or not _SLUG.match(parent)):
        raise LocalityFileError(f"{where}: bad parent {parent!r}")
    aliases = properties.get("aliases", [])
    if not isinstance(aliases, list) or not all(
        isinstance(alias, str) and 0 < len(alias.strip()) <= 80 for alias in aliases
    ):
        raise LocalityFileError(f"{where}: aliases must be names of 1-80 characters")
    aliases = tuple(dict.fromkeys(alias.strip() for alias in aliases))  # no repeats, same order
    return LocalitySpec(
        slug, name.strip(), parent, city.strip(), aliases, _shape(where, feature), source
    )


def _shape(where: str, feature: dict) -> MultiPolygon:
    try:
        shape = GEOSGeometry(json.dumps(feature.get("geometry")), srid=4326)
    except (GDALException, GEOSException, ValueError, TypeError) as error:
        raise LocalityFileError(f"{where}: unreadable shape ({error})") from error
    if isinstance(shape, Polygon):
        shape = MultiPolygon(shape, srid=4326)
    if not isinstance(shape, MultiPolygon) or shape.empty:
        raise LocalityFileError(f"{where}: the shape must be a polygon or a multipolygon")
    if not shape.valid:
        raise LocalityFileError(f"{where}: the shape is not valid ({shape.valid_reason})")
    min_x, min_y, max_x, max_y = shape.extent
    west, south, east, north = _INDIA
    if min_x < west or min_y < south or max_x > east or max_y > north:
        raise LocalityFileError(
            f"{where}: the shape is outside India (longitude/latitude swapped?)"
        )
    return shape


def _parents_first(by_slug: dict[str, LocalitySpec]) -> list[LocalitySpec]:
    ordered: list[LocalitySpec] = []
    placed: set[str] = set()

    def place(slug: str, chain: tuple[str, ...]) -> None:
        if slug in placed:
            return
        if slug in chain:
            raise LocalityFileError(f"the parents go round in a loop: {' -> '.join(chain)}")
        parent = by_slug[slug].parent
        if parent in by_slug:
            place(parent, (*chain, slug))
        placed.add(slug)
        ordered.append(by_slug[slug])

    for slug in by_slug:
        place(slug, ())
    return ordered


def _parent_of(spec: LocalitySpec) -> Locality | None:
    if spec.parent is None:
        return None
    parent = Locality.objects.filter(slug=spec.parent).first()
    if parent is None:
        raise LocalityFileError(f"{spec.slug}: its parent {spec.parent!r} doesn't exist")
    if parent.boundary is not None and not parent.boundary.buffer(_COVER_TOLERANCE_DEGREES).covers(
        spec.boundary
    ):
        raise LocalityFileError(f"{spec.slug}: its shape is not inside {parent.name}")
    return parent


def _save(spec: LocalitySpec, parent: Locality | None, result: LoadResult) -> None:
    values = {
        "name": spec.name,
        "city": spec.city,
        "parent": parent,
        "aliases": list(spec.aliases),
        "boundary": spec.boundary,
    }
    locality = Locality.objects.filter(slug=spec.slug).first()
    if locality is None:
        locality = Locality.objects.create(slug=spec.slug, **values)
        changed = list(values)
        result.created.append(spec.slug)
    else:
        changed = [
            name for name, value in values.items() if not _same(getattr(locality, name), value)
        ]
        if not changed:
            result.unchanged.append(spec.slug)
            return
        for name in changed:
            setattr(locality, name, values[name])
        locality.save(update_fields=[*changed, "updated_at"])
        result.updated.append(spec.slug)
    audit.record(
        actor=None,
        action="locality.load",
        target=locality,
        changes={"fields": changed},
        note=spec.source,
    )


def _same(current, new) -> bool:
    if isinstance(new, MultiPolygon):
        return current is not None and current.equals_exact(new, tolerance=1e-12)
    if isinstance(new, Locality) or isinstance(current, Locality):
        return getattr(current, "pk", None) == getattr(new, "pk", None)
    return current == new
