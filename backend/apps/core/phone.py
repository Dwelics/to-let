"""Indian phone numbers: one normal form (+91 and 10 digits) for storage and lookup."""

from __future__ import annotations

import re

from django.core.exceptions import ValidationError

_NON_DIGITS = re.compile(r"\D")


def normalize_indian_phone(raw: str) -> str:
    """Return the number as +91XXXXXXXXXX, or raise ValidationError.

    Accepts the ways numbers are written on To-Let boards and in forms: spaces, dashes,
    brackets, and a leading 0, 91, +91 or 0091. Mobile numbers start with 6-9. Landlines
    (for example 080 for Bengaluru) also have 10 digits once the leading 0 is dropped.
    """
    digits = _NON_DIGITS.sub("", raw or "")
    if len(digits) == 14 and digits.startswith("0091"):
        digits = digits[4:]
    elif len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] in "01":
        raise ValidationError(
            "Enter a 10-digit Indian phone number, for example 98765 43210.",
            code="invalid_phone",
        )
    return f"+91{digits}"


def validate_indian_phone(value: str) -> None:
    """Model/form validator: raises ValidationError for numbers we cannot normalise."""
    normalize_indian_phone(value)


def mask_phone(phone: str | None) -> str:
    """Return a display form that hides most digits, e.g. '+91 ••••••3210'."""
    if not phone:
        return ""
    return f"{phone[:3]} ••••••{phone[-4:]}"
