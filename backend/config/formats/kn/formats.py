"""Kannada formats for server-rendered pages (simplicity standard §8.1-8.3, D-36).

Django's own "kn" has no digit grouping at all (150000). We group the Indian way with
Western digits, as Kannada readers see prices everywhere (the CLDR default for Kannada is
Western digits). Dates are month first (the month's Kannada name, then the day): a Kannada
case ending then always follows a digit. Django translates the month names itself; the
expected output is pinned in apps/core/tests/test_money.py.
"""

DATE_FORMAT = "F j, Y"  # ನವೆಂಬರ್ 5, 2026
SHORT_DATE_FORMAT = "F j, Y"
MONTH_DAY_FORMAT = "F j"  # ನವೆಂಬರ್ 5
YEAR_MONTH_FORMAT = "F Y"
TIME_FORMAT = "g:i A"
DATETIME_FORMAT = "F j, Y, g:i A"
SHORT_DATETIME_FORMAT = "F j, Y, g:i A"
FIRST_DAY_OF_WEEK = 0
DATE_INPUT_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"]
DECIMAL_SEPARATOR = "."
THOUSAND_SEPARATOR = ","
NUMBER_GROUPING = (3, 2, 0)
