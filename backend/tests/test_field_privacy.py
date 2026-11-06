"""Every field of every project model has a privacy class (docs/data-model-v1.md §2).

A new field without a class fails here, so the data map can never silently fall behind the
code. SENSITIVE fields must also be encrypted, unless pii.SENSITIVE_PLAINTEXT_ALLOWED says why.
"""

import pytest
from django.apps import apps

from apps.core.fields import EncryptedTextField
from apps.core.pii import SENSITIVE, SENSITIVE_PLAINTEXT_ALLOWED, PrivacyClass

PROJECT_MODELS = [
    model
    for config in apps.get_app_configs()
    if config.name.startswith("apps.")
    for model in config.get_models()
]


def field_names(model) -> set[str]:
    return {field.name for field in (*model._meta.concrete_fields, *model._meta.many_to_many)}


def test_the_project_models_are_found():
    assert {model._meta.label for model in PROJECT_MODELS} >= {
        "accounts.User",
        "accounts.OtpChallenge",
        "accounts.AppSession",
        "core.AuditLog",
        "listings.AvailabilityEvent",
        "listings.Home",
        "listings.Lister",
        "listings.Listing",
        "listings.Locality",
        "media.ListingMedia",
        "privacy.ConsentRecord",
    }


@pytest.mark.parametrize("model", PROJECT_MODELS, ids=lambda model: model._meta.label)
def test_every_field_has_a_privacy_class(model):
    declared = getattr(model, "PRIVACY", None)
    assert declared is not None, f"{model._meta.label} needs a PRIVACY map"

    missing = field_names(model) - set(declared)
    unknown = set(declared) - field_names(model)
    assert not missing, f"{model._meta.label}: classify these fields: {sorted(missing)}"
    assert not unknown, f"{model._meta.label}: PRIVACY names unknown fields: {sorted(unknown)}"
    assert all(isinstance(value, PrivacyClass) for value in declared.values())


@pytest.mark.parametrize("model", PROJECT_MODELS, ids=lambda model: model._meta.label)
def test_sensitive_fields_are_encrypted_unless_explained(model):
    for name, privacy_class in model.PRIVACY.items():
        if privacy_class != SENSITIVE:
            continue
        if (model._meta.label, name) in SENSITIVE_PLAINTEXT_ALLOWED:
            continue
        field = model._meta.get_field(name)
        assert isinstance(field, EncryptedTextField), (
            f"{model._meta.label}.{name} is SENSITIVE but not encrypted"
        )
