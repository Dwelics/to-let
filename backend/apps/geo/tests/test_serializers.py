"""The public location of a home never contains the exact pin (P3-I06 acceptance)."""

from __future__ import annotations

import json
import random
import re

import pytest
from django.contrib.gis.geos import Point
from django.core.exceptions import ImproperlyConfigured
from rest_framework import serializers

from apps.core.pii import PUBLIC, fields_with_class
from apps.geo.masking import CELL_DEGREES, PUBLIC_RADIUS_M, cell_centre
from apps.geo.serializers import (
    PublicLocationSerializer,
    PublicPointField,
    home_fields_read,
    require_public,
)
from apps.listings.models import Home
from apps.listings.tests.factories import make_home

pytestmark = pytest.mark.django_db


def as_json(home) -> str:
    return json.dumps(PublicLocationSerializer(home).data)


def test_the_public_location_shape(hsr):
    home = make_home(
        locality=hsr["hsr-layout-sector-3"], location=Point(77.6387, 12.9116, srid=4326)
    )

    data = PublicLocationSerializer(home).data

    assert data == {
        "locality": {"slug": "hsr-layout-sector-3", "name": "HSR Layout Sector 3"},
        "approx_point": {"lat": 12.91275, "lng": 77.64075},
        "approx_radius_m": PUBLIC_RADIUS_M,
    }


def test_no_pin_no_point_and_no_radius():
    data = PublicLocationSerializer(make_home(location=None)).data

    assert data["approx_point"] is None
    assert data["approx_radius_m"] is None


def test_the_exact_pin_never_appears_in_the_output():
    """No number in the output is within about 11 m of the pin's longitude or latitude."""
    rng = random.Random(7)
    checked = 0
    while checked < 200:
        lon, lat = round(rng.uniform(77.55, 77.75), 7), round(rng.uniform(12.85, 13.05), 7)
        centre = cell_centre(lon, lat)
        if min(abs(lon - centre[0]), abs(lat - centre[1])) < 0.0005:
            continue  # a pin almost on a centre line: its public value is close by design
        text = as_json(make_home(location=Point(lon, lat, srid=4326)))

        numbers = [float(n) for n in re.findall(r"-?\d+\.\d+", text)]
        assert len(numbers) == 2  # lat and lng of the public point, nothing else
        assert all(abs(n - lon) > 1e-4 and abs(n - lat) > 1e-4 for n in numbers), text
        assert repr(lon) not in text
        assert repr(lat) not in text
        checked += 1


def test_it_reads_only_public_home_fields():
    read = home_fields_read(PublicLocationSerializer)

    assert read == {"locality", "public_point"}
    assert read <= set(fields_with_class(Home, PUBLIC))


def test_a_serializer_reading_the_exact_pin_is_refused_when_it_loads():
    class Leaky(PublicLocationSerializer):
        exact = PublicPointField(source="location")

    class LeakyAddress(serializers.Serializer):
        where = serializers.CharField(source="address")

    for serializer_class in (Leaky, LeakyAddress):
        with pytest.raises(ImproperlyConfigured, match="non-public Home fields"):
            require_public(serializer_class)


def test_the_point_is_rounded_to_about_a_metre():
    field = PublicPointField()

    assert field.to_representation(Point(77.640749999999, 12.912749999999)) == {
        "lat": 12.91275,
        "lng": 77.64075,
    }
    assert round(CELL_DEGREES / 2, 5) == CELL_DEGREES / 2  # centres need no more decimals
