"""What the field app may send (ADR-0007 §2.3). Every answer is optional on its own; null means
"Ask owner" (D-25: unknown is not zero). Limits catch typos; the screens offer chips anyway."""

from __future__ import annotations

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.capture.service import CAPTURE_PURPOSES
from apps.core.choices import Language
from apps.core.phone import normalize_indian_phone
from apps.listings.models import (
    AVAILABLE_STATES,
    Bhk,
    FoodPreference,
    HomeType,
    KeysWith,
    ListerRole,
    ListingType,
    TenantType,
    VisitTime,
    WaterSource,
)
from apps.media import rules

MAX_AMOUNT = 100_000_000  # ₹10 crore: anything bigger is a typo


def _amount(*, min_value: int = 0) -> serializers.IntegerField:
    return serializers.IntegerField(
        min_value=min_value, max_value=MAX_AMOUNT, allow_null=True, required=False
    )


def _months(max_value: int, *, min_value: int = 0) -> serializers.IntegerField:
    return serializers.IntegerField(
        min_value=min_value, max_value=max_value, allow_null=True, required=False
    )


def _yes_no() -> serializers.BooleanField:
    return serializers.BooleanField(allow_null=True, required=False)


class LocationSerializer(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lng = serializers.FloatField(min_value=-180, max_value=180)
    accuracy_m = serializers.FloatField(min_value=0, allow_null=True, required=False)


class HomeSerializer(serializers.Serializer):
    bhk = serializers.ChoiceField(Bhk.choices, required=False)
    home_type = serializers.ChoiceField(HomeType.choices, required=False)
    floor_number = serializers.IntegerField(
        min_value=-2, max_value=60, allow_null=True, required=False
    )
    water_sources = serializers.ListField(
        child=serializers.ChoiceField(WaterSource.choices),
        allow_empty=False,
        allow_null=True,
        required=False,
    )
    has_bike_parking = _yes_no()
    has_car_parking = _yes_no()


class ListerSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=30, required=False)
    role = serializers.ChoiceField(ListerRole.choices, required=False)
    name = serializers.CharField(max_length=80, allow_blank=True, required=False)
    preferred_language = serializers.ChoiceField(Language.choices, required=False)

    def validate_phone(self, value: str) -> str:
        try:
            return normalize_indian_phone(value)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages[0], code="invalid_phone") from error


class ListingAnswersSerializer(serializers.Serializer):
    listing_type = serializers.ChoiceField(ListingType.choices, required=False)
    rent_amount = _amount(min_value=1)
    deposit_amount = _amount()
    lease_amount = _amount(min_value=1)
    lease_term_months = _months(120, min_value=1)
    maintenance_amount = _amount()
    brokerage_amount = _amount()
    painting_charge_amount = _amount()
    notice_period_months = _months(12)
    lock_in_months = _months(36)
    tenant_types = serializers.ListField(
        child=serializers.ChoiceField(TenantType.choices),
        allow_empty=False,
        allow_null=True,
        required=False,
    )
    food_preference = serializers.ChoiceField(
        FoodPreference.choices, allow_blank=True, required=False
    )
    pets_allowed = _yes_no()
    max_occupants = _months(20)  # 0 = no limit (F1-09), null = "Ask owner"
    viewing_keys_with = serializers.ChoiceField(KeysWith.choices, allow_blank=True, required=False)
    viewing_hours_note = serializers.CharField(max_length=120, allow_blank=True, required=False)
    viewing_times = serializers.ListField(
        child=serializers.ChoiceField(VisitTime.choices),
        allow_empty=False,
        allow_null=True,
        required=False,
    )
    field_note = serializers.CharField(max_length=500, allow_blank=True, required=False)
    board_spotted_on = serializers.DateField(required=False)


class DraftSerializer(serializers.Serializer):
    location = LocationSerializer(required=False)
    home = HomeSerializer(required=False)
    lister = ListerSerializer(required=False)
    listing = ListingAnswersSerializer(required=False)


class ConsentSerializer(serializers.Serializer):
    purpose = serializers.ChoiceField(CAPTURE_PURPOSES)
    granted = serializers.BooleanField()
    occurred_at = serializers.DateTimeField(required=False)


class AvailabilitySerializer(serializers.Serializer):
    state = serializers.ChoiceField(AVAILABLE_STATES)
    available_from = serializers.DateField(allow_null=True, required=False)
    occupied_until = serializers.DateField(allow_null=True, required=False)
    occurred_at = serializers.DateTimeField()


class MediaLinksSerializer(serializers.Serializer):
    """The items of the home whose pictures (or voice note) the phone's screen shows (P3-I18)."""

    media = serializers.ListField(
        child=serializers.CharField(max_length=12),
        allow_empty=False,
        max_length=rules.MAX_MEDIA_PER_LISTING,
    )


class SignInSerializer(serializers.Serializer):
    """The team sign-in (P3-I10). The password is never trimmed or echoed back."""

    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False)
