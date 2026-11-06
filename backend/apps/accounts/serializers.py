"""Input checks for the login and account API (ADR-0003). Output is built in the views."""

from __future__ import annotations

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.accounts.otp_login import CODE_DIGITS
from apps.core.choices import Language
from apps.core.phone import normalize_indian_phone


class PhoneField(serializers.CharField):
    """An Indian phone number in any common format, returned as +91XXXXXXXXXX."""

    def __init__(self, **kwargs):
        super().__init__(max_length=20, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            return normalize_indian_phone(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc


class OtpRequestSerializer(serializers.Serializer):
    phone = PhoneField()
    # Language of the SMS text (D-21). The account's own language is set later.
    language = serializers.ChoiceField(choices=Language.choices, default=Language.ENGLISH)


class OtpVerifySerializer(serializers.Serializer):
    CLIENT_APP = "app"
    CLIENT_WEB = "web"

    phone = PhoneField()
    code = serializers.RegexField(
        rf"^\d{{{CODE_DIGITS}}}$",
        error_messages={"invalid": f"Enter the {CODE_DIGITS}-digit code."},
    )
    # The version of the privacy notice the person saw on the login screen (DPDP consent).
    privacy_notice_version = serializers.CharField(max_length=20)
    # "app" gets bearer tokens; "web" gets a session cookie (and must pass the CSRF check).
    client = serializers.ChoiceField(choices=[CLIENT_APP, CLIENT_WEB], default=CLIENT_APP)


class TokenRefreshSerializer(serializers.Serializer):
    refresh_token = serializers.CharField(max_length=200)


class DeleteAccountSerializer(serializers.Serializer):
    confirm = serializers.BooleanField()

    def validate_confirm(self, value: bool) -> bool:
        if value is not True:
            raise serializers.ValidationError('Send "confirm": true to delete your account.')
        return value
