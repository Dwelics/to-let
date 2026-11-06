"""The ops console for places: OSM boundaries are read-only, the public point is never an
input, and a pin in the wrong locality is caught on the staff form."""

from __future__ import annotations

import pytest
from django.urls import reverse

from apps.geo.tests.conftest import label_points
from apps.listings.models import Bhk, Home, HomeType
from apps.listings.tests.factories import make_home

pytestmark = pytest.mark.django_db


def test_the_locality_page_shows_the_boundary_but_never_edits_it(admin_client, hsr):
    sector = hsr["hsr-layout-sector-2"]

    content = admin_client.get(
        reverse("admin:listings_locality_change", args=[sector.pk])
    ).content.decode()

    assert "km²" in content
    assert "OpenStreetMap data (ODbL)" in content
    assert 'name="boundary"' not in content


def test_the_home_page_shows_the_public_point_read_only(admin_client):
    home = make_home(location=label_points()["hsr-layout-sector-1"])

    response = admin_client.get(reverse("admin:listings_home_change", args=[home.pk]))

    assert response.status_code == 200
    assert 'name="public_point"' not in response.content.decode()


def post_home(admin_client, locality, pin):
    return admin_client.post(
        reverse("admin:listings_home_add"),
        {
            "locality": locality.pk,
            "home_type": HomeType.HOUSE_PORTION,
            "bhk": Bhk.BHK2,
            "location": f"SRID=4326;POINT({pin.x} {pin.y})",
            "water_24x7": "unknown",
            "has_bike_parking": "unknown",
            "has_car_parking": "unknown",
        },
    )


def test_a_pin_in_the_wrong_sector_is_refused_on_the_form(admin_client, hsr):
    response = post_home(
        admin_client, hsr["hsr-layout-sector-2"], label_points()["hsr-layout-sector-6"]
    )

    assert response.status_code == 200  # the form again, with the error
    assert "it is in HSR Layout Sector 6" in response.content.decode()
    assert not Home.objects.exists()


def test_a_good_pin_is_saved_and_masked(admin_client, hsr):
    pin = label_points()["hsr-layout-sector-6"]

    response = post_home(admin_client, hsr["hsr-layout-sector-6"], pin)

    assert response.status_code == 302
    home = Home.objects.get()
    assert home.location.equals_exact(pin, tolerance=1e-9)
    assert home.public_point is not None
    assert not home.public_point.equals_exact(pin, tolerance=1e-6)
