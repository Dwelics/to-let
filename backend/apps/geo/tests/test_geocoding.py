"""Place search over our own localities (apps/geo/geocoding.py)."""

from __future__ import annotations

import pytest

from apps.geo.geocoding import LocalityGeocoder, get_geocoder, words
from apps.listings.models import Locality

pytestmark = pytest.mark.django_db


def first(text: str) -> str | None:
    places = LocalityGeocoder().search(text)
    return places[0].slug if places else None


class TestWords:
    def test_lower_case_words_without_punctuation(self):
        assert words("  HSR-Layout,  Sector #2 ") == ["hsr", "layout", "sector", "2"]

    def test_kannada_digits_become_0_to_9_and_joiners_are_ignored(self):
        assert words("ಸೆಕ್ಟರ್ ೨") == ["ಸೆಕ್ಟರ್", "2"]
        assert words("ಎಚ್‌ಎಸ್‌ಆರ್") == words("ಎಚ್ಎಸ್ಆರ್")

    def test_nothing_useful_gives_no_words(self):
        assert words("") == words("   ") == words("!!! ...") == []


class TestSearch:
    @pytest.mark.parametrize(
        "typed",
        [
            "HSR Layout Sector 2",
            "sector 2",
            "Sector-2",
            "hsr sec 2",
            "2nd sector",
            "HSR 2nd Sector",
            "hsr-layout-sector-2",
            "ಸೆಕ್ಟರ್ ೨",
            "ಸೆಕ್ಟರ್ 2",
        ],
    )
    def test_the_ways_people_write_sector_2(self, hsr, typed):
        assert first(typed) == "hsr-layout-sector-2"

    @pytest.mark.parametrize("typed", ["hsr", "HSR Layout", "Hosur Sarjapur", "ಎಚ್ಎಸ್ಆರ್"])
    def test_the_layout_comes_first_for_its_own_names(self, hsr, typed):
        assert first(typed) == "hsr-layout"

    def test_hsr_finds_all_eight_with_a_big_enough_limit(self, hsr):
        places = LocalityGeocoder().search("hsr", limit=10)

        assert len(places) == 8
        assert len(LocalityGeocoder().search("hsr")) == 5  # default limit

    def test_unknown_places_and_empty_queries_find_nothing(self, hsr):
        assert LocalityGeocoder().search("Koramangala") == []
        assert LocalityGeocoder().search("   ") == []
        assert LocalityGeocoder().search("hsr", limit=0) == []

    def test_switched_off_localities_are_not_offered(self, hsr):
        Locality.objects.filter(slug="hsr-layout-sector-2").update(is_active=False)

        assert first("sector 2") is None

    def test_a_place_has_a_public_point_inside_it_and_its_parent(self, hsr):
        sector, layout = LocalityGeocoder().search("sector 2")[0], first_place("hsr layout")

        assert sector.name == "HSR Layout Sector 2"
        assert sector.parent_name == "HSR Layout"
        assert sector.boundary.covers(sector.point)
        assert layout.parent_name is None

    def test_a_locality_without_a_shape_has_no_point(self, db):
        Locality.objects.create(name="Test Nagar", slug="test-nagar")

        place = LocalityGeocoder().search("test nagar")[0]

        assert place.point is None
        assert place.boundary is None

    def test_the_default_geocoder_is_ours(self):
        assert isinstance(get_geocoder(), LocalityGeocoder)


def first_place(text: str):
    return LocalityGeocoder().search(text)[0]
