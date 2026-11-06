"""Reusable model fields."""

from __future__ import annotations

from django import forms
from django.contrib.postgres.fields import ArrayField
from django.core.validators import MaxLengthValidator
from django.db import models

from apps.core import crypto


class EncryptedTextField(models.TextField):
    """Text that is encrypted before it reaches the database (ADR-0002).

    Python code sees plain text; the database only ever holds ciphertext. Only `isnull`
    lookups work, because ciphertext is random: to find a value, search a keyed-hash field
    (for example `phone_hash`) instead.
    """

    description = "Text encrypted at rest"

    def __init__(self, *args, plaintext_max_length: int | None = None, **kwargs):
        self.plaintext_max_length = plaintext_max_length
        super().__init__(*args, **kwargs)
        if plaintext_max_length is not None:
            # An instance attribute, so the shared class list is never changed.
            self.default_validators = [MaxLengthValidator(plaintext_max_length)]

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.plaintext_max_length is not None:
            kwargs["plaintext_max_length"] = self.plaintext_max_length
        return name, path, args, kwargs

    def from_db_value(self, value, expression, connection):
        if value is None:
            return None
        return crypto.decrypt(value)

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value is None or (value == "" and self.null):
            return None
        return crypto.encrypt(value)

    def get_lookup(self, lookup_name):
        if lookup_name != "isnull":
            # Django then raises "Unsupported lookup" instead of silently matching nothing.
            return None
        return super().get_lookup(lookup_name)

    def formfield(self, **kwargs):
        defaults = {"max_length": self.plaintext_max_length}
        if self.plaintext_max_length is not None and self.plaintext_max_length <= 255:
            defaults["widget"] = forms.TextInput
        return super().formfield(**{**defaults, **kwargs})


class ChoiceArrayField(ArrayField):
    """A list of choices (for example allowed tenant types), shown as checkboxes in forms.

    With null=True, ticking nothing stores NULL, which the product shows as "Ask owner".
    """

    def formfield(self, **kwargs):
        defaults = {
            "form_class": forms.TypedMultipleChoiceField,
            "choices": self.base_field.choices,
            "coerce": self.base_field.to_python,
            "empty_value": None if self.null else [],
            "widget": forms.CheckboxSelectMultiple,
        }
        defaults.update(kwargs)
        # Skip ArrayField's comma-separated text input; use Field.formfield with our defaults.
        return super(ArrayField, self).formfield(**defaults)
