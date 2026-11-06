import pytest
from django.core.exceptions import ValidationError

from apps.core.phone import mask_phone, normalize_indian_phone


@pytest.mark.parametrize(
    "raw",
    [
        "9876543210",
        "98765 43210",
        "098765-43210",
        "+91 98765 43210",
        "91-98765-43210",
        "0091 9876543210",
        "(+91) 98765.43210",
    ],
)
def test_common_formats_become_one_number(raw):
    assert normalize_indian_phone(raw) == "+919876543210"


def test_bengaluru_landline():
    assert normalize_indian_phone("080 2345 6789") == "+918023456789"


@pytest.mark.parametrize(
    "raw", ["", "12345", "1234567890", "0123456789", "+1 415 555 0100", "98765432101234"]
)
def test_numbers_we_cannot_read_are_rejected(raw):
    with pytest.raises(ValidationError):
        normalize_indian_phone(raw)


def test_mask_phone_hides_most_digits():
    assert mask_phone("+919876543210") == "+91 ••••••3210"
    assert mask_phone(None) == ""
