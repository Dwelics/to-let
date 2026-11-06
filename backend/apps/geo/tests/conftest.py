"""Shared test data: the real HSR Layout file, loaded into the temporary test database."""

from __future__ import annotations

import json

import pytest
from django.contrib.gis.geos import Point

from apps.geo.localities import DATA_DIR, load_localities
from apps.listings.models import Locality

HSR_FILE = DATA_DIR / "hsr-layout.geojson"


def hsr_data() -> dict:
    return json.loads(HSR_FILE.read_text(encoding="utf-8"))


def label_points() -> dict[str, Point]:
    """Each locality's OSM label point (inside it, placed by the mapper). OSM data, ODbL."""
    return {
        feature["properties"]["slug"]: Point(*feature["properties"]["osm"]["label"], srid=4326)
        for feature in hsr_data()["features"]
    }


@pytest.fixture
def hsr(db) -> dict[str, Locality]:
    """HSR Layout + its 7 sectors, by slug."""
    load_localities([HSR_FILE])
    return {locality.slug: locality for locality in Locality.objects.all()}
