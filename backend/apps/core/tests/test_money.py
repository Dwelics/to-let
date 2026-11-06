"""Rupee amounts and India formats (simplicity standard §8.2-8.3, D-36)."""

from __future__ import annotations

import datetime

import pytest
from django.utils import translation
from django.utils.formats import date_format, number_format

from apps.core.money import group, lakhs, rupees


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (0, "0"),
        (500, "500"),
        (8500, "8,500"),
        (22000, "22,000"),
        (150000, "1,50,000"),
        (1500000, "15,00,000"),
        (25000000, "2,50,00,000"),
    ],
)
def test_indian_grouping(amount, expected):
    assert group(amount) == expected


@pytest.mark.parametrize("language", ["en", "kn", "hi"])
def test_grouping_does_not_depend_on_the_language(language):
    # Django's own "kn" has no grouping and "en" groups the Western way; money must not care.
    with translation.override(language):
        assert rupees(150000) == "₹1,50,000"


@pytest.mark.parametrize(
    ("amount", "expected"),
    [(150000, "1.5"), (500000, "5"), (1234567, "12.35"), (250000, "2.5"), (10000000, "100")],
)
def test_lakhs(amount, expected):
    assert lakhs(amount) == expected


class TestFormatModule:
    """config/formats: what server-rendered pages show (FORMAT_MODULE_PATH)."""

    day = datetime.date(2026, 11, 5)

    def test_english_dates_are_day_first_and_never_numbers_only(self):
        with translation.override("en"):
            assert date_format(self.day) == "5 Nov 2026"
            assert date_format(self.day, "SHORT_DATE_FORMAT") == "5 Nov 2026"
            assert date_format(self.day, "MONTH_DAY_FORMAT") == "5 Nov"

    def test_kannada_dates_are_month_first(self):
        with translation.override("kn"):
            assert date_format(self.day, "MONTH_DAY_FORMAT") == "ನವೆಂಬರ್ 5"
            assert date_format(self.day) == "ನವೆಂಬರ್ 5, 2026"

    @pytest.mark.parametrize("language", ["en", "kn"])
    def test_number_grouping_is_indian_in_both_languages(self, language):
        with translation.override(language):
            assert number_format(150000, force_grouping=True) == "1,50,000"
            assert number_format(25000000, force_grouping=True) == "2,50,00,000"
