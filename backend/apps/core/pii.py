"""Privacy class of every model field: who may see it (docs/data-model-v1.md §2).

Each project model declares `PRIVACY = {field_name: class}`. tests/test_field_privacy.py fails
when a field is added without a class, so the data map can never silently fall behind the code.
"""

from __future__ import annotations

from enum import StrEnum


class PrivacyClass(StrEnum):
    PUBLIC = "public"  # safe to show anyone (web, app, search engines)
    INTERNAL = "internal"  # operational data, not about a person: staff only
    PERSONAL = "personal"  # about a person (DPDP personal data): the person + staff who need it
    SENSITIVE = "sensitive"  # phone, exact address/location, documents: encrypted, access logged


PUBLIC = PrivacyClass.PUBLIC
INTERNAL = PrivacyClass.INTERNAL
PERSONAL = PrivacyClass.PERSONAL
SENSITIVE = PrivacyClass.SENSITIVE

# SENSITIVE fields must be encrypted (EncryptedTextField) unless listed here with a reason.
_SHA256_OF_RANDOM_REASON = "SHA-256 of a random 256-bit token; the token itself is never stored."

SENSITIVE_PLAINTEXT_ALLOWED: dict[tuple[str, str], str] = {
    ("accounts.User", "password"): "Already a salted one-way hash, never the real password.",
    ("accounts.OtpChallenge", "code_hash"): (
        "A keyed one-way hash (HMAC-SHA256 with the server secret) of a login code that "
        "expires in minutes; never the code itself."
    ),
    ("accounts.AppSession", "access_token_hash"): _SHA256_OF_RANDOM_REASON,
    ("accounts.AppSession", "refresh_token_hash"): _SHA256_OF_RANDOM_REASON,
    ("accounts.AppSession", "previous_refresh_hash"): _SHA256_OF_RANDOM_REASON,
    ("listings.Home", "location"): (
        "PostGIS must read it to compute the masked `public_point` and for staff checks (pin "
        "vs locality, photo GPS). Never returned by public APIs, and public search never "
        "filters on it: the public sees and searches `public_point` (apps/geo, ADR-0005)."
    ),
}


def fields_with_class(model, privacy_class: PrivacyClass) -> list[str]:
    """Return the names of a model's fields in one privacy class (e.g. for public serializers)."""
    return [name for name, value in model.PRIVACY.items() if value == privacy_class]
