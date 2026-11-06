"""English (India) formats for server-rendered pages (simplicity standard §8.2-8.3, D-36).

Django's own "en" groups digits the Western way (150,000) and prints US dates (11/05/2026);
India reads 1,50,000 and 5 Nov 2026. A date made only of numbers is never shown: 05/11 could
be 5 November or 11 May. Money is formatted by apps/core/money.py, not by these settings.
"""

DATE_FORMAT = "j M Y"  # 5 Nov 2026
SHORT_DATE_FORMAT = "j M Y"
MONTH_DAY_FORMAT = "j M"  # 5 Nov
YEAR_MONTH_FORMAT = "M Y"  # Nov 2026
TIME_FORMAT = "g:i A"  # 6:05 PM
DATETIME_FORMAT = "j M Y, g:i A"
SHORT_DATETIME_FORMAT = "j M Y, g:i A"
FIRST_DAY_OF_WEEK = 0  # Sunday, as Indian calendars print it
# Typed dates: ISO first, then the Indian day-first forms. Never month-first.
DATE_INPUT_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"]
DECIMAL_SEPARATOR = "."
THOUSAND_SEPARATOR = ","
NUMBER_GROUPING = (3, 2, 0)  # 1,50,000 and 2,50,00,000
