"""Locality boundaries from OpenStreetMap: the HSR file, the loader, lookups and the pin check."""

from __future__ import annotations

import copy
import json
from io import StringIO

import pytest
from django.contrib.gis.db.models.functions import Area
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command

from apps.core.models import AuditLog
from apps.geo.localities import (
    DATA_DIR,
    LocalityFileError,
    load_localities,
    locality_for_point,
    pin_problem,
)
from apps.geo.tests.conftest import HSR_FILE, hsr_data, label_points
from apps.listings.models import Locality
from apps.listings.tests.factories import make_home, make_locality

pytestmark = pytest.mark.django_db

SECTORS = [f"hsr-layout-sector-{n}" for n in range(1, 8)]
# A point in Koramangala 3rd Block, outside HSR Layout (OSM place node, ODbL).
KORAMANGALA = Point(77.6254034, 12.9282918, srid=4326)


def write(tmp_path, data: dict, name: str = "areas.geojson"):
    path = tmp_path / name
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def square(west: float, south: float, size: float) -> dict:
    ring = [
        [west, south],
        [west + size, south],
        [west + size, south + size],
        [west, south + size],
        [west, south],
    ]
    return {"type": "Polygon", "coordinates": [ring]}


def one_area(**properties) -> dict:
    """A minimal valid file with one locality (test data only, not OSM)."""
    base = {"slug": "test-area", "name": "Test Area", "parent": None, "aliases": []}
    base.update(properties)
    return {
        "type": "FeatureCollection",
        "attribution": "© OpenStreetMap contributors",
        "license": "ODbL-1.0",
        "features": [
            {"type": "Feature", "properties": base, "geometry": square(77.60, 12.90, 0.01)}
        ],
    }


class TestTheHsrFile:
    def test_it_carries_the_osm_attribution_and_licence(self):
        data = hsr_data()
        readme = (DATA_DIR / "README.md").read_text(encoding="utf-8")

        assert data["attribution"] == "© OpenStreetMap contributors"
        assert data["license"] == "ODbL-1.0"
        assert data["source"]["osm_base"]
        assert "ODbL" in readme
        assert "https://www.openstreetmap.org/copyright" in readme

    def test_it_holds_hsr_layout_and_its_seven_sectors(self, hsr):
        layout = hsr["hsr-layout"]

        assert sorted(hsr) == ["hsr-layout", *SECTORS]
        assert layout.parent is None
        assert {"HSR", "Hosur-Sarjapur Road Layout"} <= set(layout.aliases)
        assert any("ಎಚ್" in alias for alias in layout.aliases)  # the Kannada name
        for slug in SECTORS:
            sector = hsr[slug]
            number = slug[-1]
            assert sector.name == f"HSR Layout Sector {number}"
            assert sector.parent == layout
            assert f"HSR Sector {number}" in sector.aliases
            assert isinstance(sector.boundary, MultiPolygon)
            assert sector.boundary.srid == 4326
            assert sector.boundary.valid

    def test_the_sectors_fill_the_layout_without_overlapping(self, hsr):
        layout = hsr["hsr-layout"].boundary
        sectors = [hsr[slug].boundary for slug in SECTORS]
        union = sectors[0]
        for sector in sectors[1:]:
            union = union.union(sector)

        assert layout.sym_difference(union).area < 1e-12
        for i, first in enumerate(sectors):
            for second in sectors[i + 1 :]:
                assert first.intersection(second).area < 1e-12

    def test_the_layout_is_about_six_and_a_half_square_km(self, hsr):
        area = Locality.objects.annotate(a=Area("boundary")).get(slug="hsr-layout").a

        assert 6.0 < area.sq_km < 7.5

    def test_each_osm_label_point_is_found_in_its_own_sector(self, hsr):
        labels = label_points()

        for slug in SECTORS:
            assert locality_for_point(labels[slug]) == hsr[slug]


class TestLoading:
    def test_the_first_load_creates_all_and_audits_each(self):
        result = load_localities([HSR_FILE])

        assert sorted(result.created) == ["hsr-layout", *SECTORS]
        assert result.updated == result.unchanged == []
        logs = AuditLog.objects.filter(action="locality.load")
        assert logs.count() == 8
        assert all("OpenStreetMap data of 2026-11-05" in log.note for log in logs)

    def test_loading_again_changes_nothing(self, hsr):
        before = AuditLog.objects.count()

        result = load_localities([HSR_FILE])

        assert result.created == result.updated == []
        assert len(result.unchanged) == 8
        assert AuditLog.objects.count() == before

    def test_a_changed_name_or_shape_is_updated_and_audited(self, hsr, tmp_path):
        data = hsr_data()
        sector = next(f for f in data["features"] if f["properties"]["slug"] == SECTORS[0])
        sector["properties"]["aliases"].append("First Sector")
        layout = next(f for f in data["features"] if f["properties"]["slug"] == "hsr-layout")
        layout["properties"]["name"] = "HSR Layout (Hosur-Sarjapur Road)"

        result = load_localities([write(tmp_path, data)])

        assert sorted(result.updated) == ["hsr-layout", SECTORS[0]]
        assert "First Sector" in Locality.objects.get(slug=SECTORS[0]).aliases
        log = AuditLog.objects.filter(action="locality.load").latest("pk")
        assert log.changes == {"fields": ["aliases"]}

    def test_a_dry_run_saves_nothing(self):
        result = load_localities([HSR_FILE], dry_run=True)

        assert len(result.created) == 8
        assert not Locality.objects.exists()
        assert not AuditLog.objects.exists()

    def test_a_locality_staff_switched_off_stays_off(self, hsr):
        Locality.objects.filter(slug=SECTORS[0]).update(is_active=False)

        load_localities([HSR_FILE])

        assert not Locality.objects.get(slug=SECTORS[0]).is_active

    def test_a_plain_polygon_is_stored_as_a_multipolygon(self, tmp_path):
        load_localities([write(tmp_path, one_area())])

        assert isinstance(Locality.objects.get(slug="test-area").boundary, MultiPolygon)

    def test_a_parent_already_in_the_database_is_found(self, hsr, tmp_path):
        inside = one_area(slug="hsr-test-block", name="Test Block", parent="hsr-layout")
        inside["features"][0]["geometry"] = square(77.6405, 12.9100, 0.001)

        load_localities([write(tmp_path, inside)])

        assert Locality.objects.get(slug="hsr-test-block").parent == hsr["hsr-layout"]

    def test_the_command_reports_what_it_did(self):
        out = StringIO()

        call_command("load_localities", stdout=out)
        call_command("load_localities", "--dry-run", stdout=out)

        text = out.getvalue()
        assert "8 created, 0 updated, 0 unchanged, from hsr-layout.geojson." in text
        assert "0 created, 0 updated, 8 unchanged" in text
        assert "Dry run: nothing was saved." in text
        assert "© OpenStreetMap contributors" in text

    def test_if_empty_loads_only_into_an_empty_table(self):
        out = StringIO()

        call_command("load_localities", "--if-empty", stdout=out)
        Locality.objects.filter(slug="hsr-layout").update(name="Changed by staff")
        call_command("load_localities", "--if-empty", stdout=out)

        assert "8 created" in out.getvalue()
        assert "nothing to do (--if-empty)" in out.getvalue()
        assert Locality.objects.count() == 8
        assert Locality.objects.get(slug="hsr-layout").name == "Changed by staff"

    def test_the_command_refuses_a_bad_file_and_saves_nothing(self, tmp_path):
        bad = one_area(slug="Not A Slug")

        with pytest.raises(CommandError, match=r"Nothing was saved: .*bad slug"):
            call_command("load_localities", str(write(tmp_path, bad)), stdout=StringIO())
        assert not Locality.objects.exists()


def _without(key):
    data = one_area()
    del data[key]
    return data


def _with_file(**changes):
    data = one_area()
    data.update(changes)
    return data


def _with_geometry(geometry):
    data = one_area()
    data["features"][0]["geometry"] = geometry
    return data


def _two(first: dict, second: dict) -> dict:
    data = one_area(**first)
    extra = copy.deepcopy(data["features"][0])
    extra["properties"].update({"slug": "second-area", "name": "Second", **second})
    data["features"].append(extra)
    return data


BOW_TIE = {
    "type": "Polygon",
    "coordinates": [
        [[77.60, 12.90], [77.61, 12.91], [77.61, 12.90], [77.60, 12.91], [77.60, 12.90]]
    ],
}


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({"type": "Feature"}, "FeatureCollection"),
        (_without("attribution"), "attribution"),
        (_with_file(license="CC-BY-4.0"), "ODbL-1.0"),
        (_with_file(features=[]), "no localities"),
        (one_area(slug="HSR Layout"), "bad slug"),
        (one_area(name=""), "name"),
        (one_area(city=""), "city"),
        (one_area(parent="Not A Slug"), "bad parent"),
        (one_area(aliases=["ok", ""]), "aliases"),
        (one_area(aliases="HSR"), "aliases"),
        (_with_geometry(None), "unreadable shape"),
        (_with_geometry({"type": "Point", "coordinates": [77.6, 12.9]}), "polygon"),
        (_with_geometry(BOW_TIE), "not valid"),
        (_with_geometry(square(12.90, 77.60, 0.01)), "outside India"),
        (_two({}, {"slug": "test-area"}), "defined twice"),
        (one_area(parent="no-such-area"), "doesn't exist"),
        (_two({"parent": "second-area"}, {"parent": "test-area"}), "loop"),
        (one_area(parent="test-area"), "loop"),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_bad_files_are_refused_and_nothing_is_saved(tmp_path, data, reason):
    with pytest.raises(LocalityFileError, match=reason):
        load_localities([write(tmp_path, data)])
    assert not Locality.objects.exists()


def test_a_child_outside_its_parent_is_refused(tmp_path):
    data = _two({}, {"parent": "test-area"})
    data["features"][1]["geometry"] = square(77.70, 12.90, 0.01)  # next to, not inside

    with pytest.raises(LocalityFileError, match="not inside Test Area"):
        load_localities([write(tmp_path, data)])
    assert not Locality.objects.exists()


def test_a_file_that_is_not_json_is_refused(tmp_path):
    path = tmp_path / "broken.geojson"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(LocalityFileError, match="not a readable JSON file"):
        load_localities([path])


class TestLocalityForPoint:
    def test_the_smallest_locality_wins(self, hsr):
        point = label_points()["hsr-layout-sector-3"]

        assert hsr["hsr-layout"].boundary.covers(point)
        assert locality_for_point(point) == hsr["hsr-layout-sector-3"]

    def test_a_point_outside_every_locality_has_none(self, hsr):
        assert locality_for_point(KORAMANGALA) is None

    def test_switched_off_localities_are_skipped(self, hsr):
        point = label_points()["hsr-layout-sector-3"]
        Locality.objects.filter(slug="hsr-layout-sector-3").update(is_active=False)

        assert locality_for_point(point) == hsr["hsr-layout"]


class TestPinCheck:
    def test_a_pin_inside_its_locality_is_fine(self, hsr):
        home = make_home(locality=hsr["hsr-layout-sector-2"], location=label_points()[SECTORS[1]])

        assert pin_problem(home) is None
        home.full_clean()

    def test_a_pin_in_another_sector_is_refused_and_the_right_one_named(self, hsr):
        home = make_home(locality=hsr["hsr-layout-sector-2"], location=label_points()[SECTORS[5]])

        with pytest.raises(ValidationError) as error:
            home.full_clean()

        message = error.value.message_dict["location"][0]
        assert "outside HSR Layout Sector 2" in message
        assert "it is in HSR Layout Sector 6" in message

    def test_a_pin_a_few_metres_over_the_border_is_tolerated(self, hsr):
        layout = hsr["hsr-layout"]
        west_x, west_y = min(layout.boundary.coords[0][0], key=lambda xy: xy[0])
        just_outside = Point(west_x - 0.0002, west_y, srid=4326)  # about 22 m west
        far_outside = Point(west_x - 0.002, west_y, srid=4326)  # about 220 m west

        assert not layout.boundary.covers(just_outside)
        assert pin_problem(make_home(locality=layout, location=just_outside)) is None
        problem = pin_problem(make_home(locality=layout, location=far_outside))
        assert problem.startswith("The map pin is outside HSR Layout")
        assert "outside every locality we know" in problem

    def test_no_shape_or_no_pin_means_no_check(self, hsr):
        no_shape = make_locality()

        assert pin_problem(make_home(locality=no_shape, location=KORAMANGALA)) is None
        assert pin_problem(make_home(locality=hsr["hsr-layout"], location=None)) is None

    def test_a_polygon_type_shape_is_checked_too(self):
        area = make_locality(
            boundary=MultiPolygon(Polygon.from_bbox((77.60, 12.90, 77.61, 12.91)), srid=4326)
        )

        assert (
            pin_problem(make_home(locality=area, location=Point(77.605, 12.905, srid=4326))) is None
        )
        assert (
            pin_problem(make_home(locality=area, location=Point(77.70, 12.905, srid=4326)))
            is not None
        )
