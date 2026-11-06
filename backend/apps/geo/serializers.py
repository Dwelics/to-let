"""What anyone may see about where a home is (the base of P4-I01's public listing card).

Only PUBLIC fields of `Home` (apps.core.pii) are read: the locality and the masked point.
Never `location` (the exact pin), `address` or `building_name`. The check at the bottom runs
when the module loads and reads the fields the serializer really declares, so adding a
non-public field fails at once, not in production.
"""

from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured
from rest_framework import serializers

from apps.core.pii import PUBLIC, fields_with_class
from apps.geo.masking import PUBLIC_RADIUS_M
from apps.listings.models import Home


class LocalityRefSerializer(serializers.Serializer):
    slug = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)


class PublicPointField(serializers.Field):
    """{"lat": .., "lng": ..} rounded to 5 decimals (about 1 m): cell centres need no more."""

    def __init__(self, **kwargs):
        kwargs["read_only"] = True
        super().__init__(**kwargs)

    def to_representation(self, value):
        return {"lat": round(value.y, 5), "lng": round(value.x, 5)}


class PublicLocationSerializer(serializers.Serializer):
    """`{"locality": {...}, "approx_point": {...} or null, "approx_radius_m": 360 or null}`.

    The home is somewhere within `approx_radius_m` of `approx_point`. The exact address is
    shared only after the owner accepts a visit (plan §9.10)."""

    locality = LocalityRefSerializer(read_only=True)
    approx_point = PublicPointField(source="public_point", allow_null=True)
    approx_radius_m = serializers.SerializerMethodField()

    def get_approx_radius_m(self, home: Home) -> int | None:
        return PUBLIC_RADIUS_M if home.public_point is not None else None


def home_fields_read(serializer_class: type[serializers.Serializer]) -> set[str]:
    """The Home fields a serializer reads (method fields compute from public data only)."""
    return {
        field.source.split(".")[0]
        for field in serializer_class().fields.values()
        if field.source != "*"
    }


def require_public(serializer_class: type[serializers.Serializer]) -> None:
    not_public = home_fields_read(serializer_class) - set(fields_with_class(Home, PUBLIC))
    if not_public:
        raise ImproperlyConfigured(
            f"{serializer_class.__name__} reads non-public Home fields: {sorted(not_public)}"
        )


require_public(PublicLocationSerializer)
