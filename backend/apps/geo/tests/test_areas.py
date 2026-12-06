"""Bengaluru's areas with PIN codes (D-68): the file, the loader, the nearest area, the place
search by name and by PIN code. TEST DATA ONLY: made-up areas."""

from __future__ import annotations

import json

import pytest
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.core.management import call_command

from apps.geo import areas
from apps.geo.geocoding import get_geocoder
from apps.geo.localities import locality_for_point
from apps.listings.models import Locality
from apps.listings.tests.factories import make_locality

pytestmark = pytest.mark.django_db

ROWS = [
    ["koramangala-560095", "Koramangala", "ಕೋರಮಂಗಲ", "suburb", "560095",
     "Bengaluru Urban", 77.6245, 12.9352, "n1"],
    ["koramangala-562110", "Koramangala", "ಕೋರಮಂಗಲ", "village", "562110",
     "Bengaluru Rural", 77.70, 13.24, "n2"],
    ["koralur-560067", "Koralur", "", "village", "560067", "Bengaluru Urban", 77.77, 13.05, "n3"],
    ["sector-2-560102", "Sector 2", "ಸೆಕ್ಟರ್ ೨", "quarter", "560102",
     "Bengaluru Urban", 77.645, 12.915, "n4"],
    ["sector-2-560064", "Sector 2", "", "quarter", "560064", "Bengaluru Urban", 77.59, 13.10, "n5"],
]  # fmt: skip


def write_file(tmp_path, rows=ROWS):
    path = tmp_path / "areas.json"
    path.write_text(
        json.dumps({"columns": areas.COLUMNS, "areas": rows}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def hsr_sector_2():
    box = MultiPolygon(Polygon.from_bbox((77.64, 12.91, 77.66, 12.93)), srid=4326)
    return make_locality(
        name="HSR Layout Sector 2", slug="hsr-layout-sector-2", boundary=box, aliases=["Sector 2"]
    )


def test_the_file_becomes_areas_with_a_point_a_pin_code_and_a_kannada_name(tmp_path):
    result = areas.load_areas(write_file(tmp_path))
    assert len(result.created) == 5
    kora = Locality.objects.get(slug="koramangala-560095")
    assert (kora.pincode, kora.name_kn, kora.kind, kora.district) == (
        "560095",
        "ಕೋರಮಂಗಲ",
        "suburb",
        "Bengaluru Urban",
    )
    assert kora.boundary is None
    assert (round(kora.point.x, 4), round(kora.point.y, 4)) == (77.6245, 12.9352)
    assert kora.label("kn") == "ಕೋರಮಂಗಲ"
    assert kora.label("en") == "Koramangala"


def test_loading_again_changes_nothing(tmp_path):
    path = write_file(tmp_path)
    areas.load_areas(path)
    again = areas.load_areas(path)
    assert (len(again.created), len(again.updated), len(again.unchanged)) == (0, 0, 5)


def test_a_drawn_area_takes_the_pin_code_of_the_same_place_but_not_of_its_namesake(tmp_path):
    """ "Sector 2" inside HSR's shape is HSR Layout Sector 2; "Sector 2" in Yelahanka is another
    place, added on its own."""
    sector = hsr_sector_2()
    result = areas.load_areas(write_file(tmp_path))
    sector.refresh_from_db()
    assert result.merged == ["sector-2-560102"]
    assert sector.pincode == "560102"
    assert sector.name_kn == ""  # "ಸೆಕ್ಟರ್ ೨" is not "HSR Layout Sector 2" in Kannada
    assert sector.point is not None  # a point inside its shape
    assert Locality.objects.filter(slug="sector-2-560064", boundary__isnull=True).exists()
    assert not Locality.objects.filter(slug="sector-2-560102").exists()


def test_a_point_finds_the_drawn_area_first_then_a_near_area_then_any_place_in_india(tmp_path):
    sector = hsr_sector_2()
    areas.load_areas(write_file(tmp_path))
    assert locality_for_point(Point(77.65, 12.92, srid=4326)) == sector
    near_kora = Point(77.626, 12.937, srid=4326)
    assert locality_for_point(near_kora).slug == "koramangala-560095"
    # 29 km from Koramangala, 30 km from HSR, nothing within 3 km: the nearest place anywhere
    # in India (D-69).
    assert locality_for_point(Point(77.40, 12.80, srid=4326)).slug == "koramangala-560095"
    dubai = Point(55.27, 25.2, srid=4326)
    assert locality_for_point(dubai) is None


def test_the_place_search_knows_kannada_pin_codes_and_puts_big_areas_first(tmp_path):
    areas.load_areas(write_file(tmp_path))
    geocoder = get_geocoder()
    found = [(p.slug, p.pincode) for p in geocoder.search("kora", limit=5)]
    assert found[0] == ("koramangala-560095", "560095")  # the suburb before the village
    assert {p.slug for p in geocoder.search("ಕೋರ")} >= {"koramangala-560095"}
    assert [p.slug for p in geocoder.search("560095")] == ["koramangala-560095"]
    assert {p.slug for p in geocoder.search("5600")} == {
        "koramangala-560095",
        "koralur-560067",
        "sector-2-560064",
    }  # 560102 starts with 5601


def test_the_command_loads_only_once_with_if_empty(tmp_path, capsys):
    path = write_file(tmp_path)
    call_command("load_areas", "--file", str(path), "--if-empty")
    call_command("load_areas", "--file", str(path), "--if-empty")
    out = capsys.readouterr().out
    assert "5 created" in out
    assert "nothing to do" in out


def test_a_broken_file_saves_nothing(tmp_path):
    path = write_file(tmp_path, [["only-a-slug"]])
    with pytest.raises(areas.AreaFileError):
        areas.load_areas(path)
    assert not Locality.objects.exists()


# ---- All of India (D-69): a file per state ----------------------------------------------------
INDIA_ROWS = [
    ["mumbai-maharashtra", "Mumbai", "ಮುಂಬೈ", "city", "", "", 72.8777, 19.076, "n10",
     "Maharashtra", ["Bombay"]],
    ["andheri-west-maharashtra", "Andheri West", "", "suburb", "400053", "", 72.8368, 19.1363,
     "n11", "Maharashtra", []],
    ["koraput-odisha", "Koraput", "", "town", "764020", "", 82.71, 18.81, "n12", "Odisha", []],
]  # fmt: skip


def write_state(tmp_path, rows=INDIA_ROWS, name="maharashtra.json"):
    path = tmp_path / name
    path.write_text(
        json.dumps({"columns": areas.INDIA_COLUMNS, "state": "Maharashtra", "areas": rows}),
        encoding="utf-8",
    )
    return path


def test_a_state_file_gives_places_their_state_and_other_names(tmp_path):
    areas.load_areas(write_state(tmp_path))
    mumbai = Locality.objects.get(slug="mumbai-maharashtra")
    assert (mumbai.state, mumbai.kind, mumbai.aliases) == (
        "Maharashtra",
        "city",
        ["ಮುಂಬೈ", "Bombay"],
    )
    assert " bombay " in mumbai.search_text  # filled for the rows made in bulk too
    geocoder = get_geocoder()
    assert [p.slug for p in geocoder.search("bombay")] == ["mumbai-maharashtra"]
    assert [p.slug for p in geocoder.search("andheri")] == ["andheri-west-maharashtra"]
    assert geocoder.search("andheri")[0].state == "Maharashtra"


def test_every_start_loads_a_new_file_once(tmp_path):
    bengaluru, state = write_file(tmp_path), write_state(tmp_path)
    first = areas.load_areas([bengaluru], only_new=True)
    assert len(first.created) == 5
    second = areas.load_areas([bengaluru, state], only_new=True)
    assert second.skipped_files == ["areas.json"]  # loaded before
    assert len(second.created) == 3  # the new state's places


def test_places_where_to_let_has_homes_come_first_among_equal_matches(tmp_path):
    from django.core.cache import cache

    from apps.listings.models import PublicationState
    from apps.listings.tests.factories import make_home, make_listing_in

    areas.load_areas([write_file(tmp_path), write_state(tmp_path)])
    cache.clear()
    assert get_geocoder().search("kora")[0].slug == "koraput-odisha"  # a town before a suburb
    kora = Locality.objects.get(slug="koramangala-560095")
    make_listing_in(PublicationState.PUBLISHED, home=make_home(locality=kora, location=kora.point))
    cache.clear()
    assert get_geocoder().search("kora")[0].slug == "koramangala-560095"
