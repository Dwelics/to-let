"""The server's words and formats (apps/core/words.py, D-36): the copy deck's bundle."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from apps.core import icons, words
from apps.core.words import ago, day_month, money, months, t

NOW = datetime(2026, 11, 8, 12, 0)


def test_every_key_has_both_languages():
    assert len(words.deck()) > 500
    assert all(
        set(row) == {"en", "kn"} and row["en"] and row["kn"] for row in words.deck().values()
    )


def test_placeholders_are_filled_in_and_unknown_keys_are_bugs():
    assert t("listing.rent", "en", amount="22,000") == "₹22,000 a month"
    assert t("listing.rent", "kn", amount="22,000") == "ತಿಂಗಳಿಗೆ ₹22,000"
    assert t("listing.rent", "fr", amount="1") == "₹1 a month"  # any other language: English
    with pytest.raises(KeyError):
        t("no.such.key", "en")


def test_money_has_indian_grouping_in_both_languages():
    assert money(150000, "en") == money(150000, "kn") == "₹1,50,000"
    assert money(8500, "kn") == "₹8,500"


def test_months_and_dates_in_words():
    assert months(1, "en") == "1 month"
    assert months(2, "kn") == "2 ತಿಂಗಳು"
    assert day_month(date(2026, 12, 1), "en") == "1 Dec"
    assert day_month(date(2026, 12, 1), "kn") == "ಡಿಸೆಂಬರ್ 1"  # month first (standard §8.3)


@pytest.mark.parametrize(
    ("before", "english"),
    [
        (timedelta(minutes=20), "just now"),
        (timedelta(minutes=70), "1 hour ago"),
        (timedelta(hours=5), "5 hours ago"),
        (timedelta(hours=30), "yesterday"),
        (timedelta(days=3, hours=2), "3 days ago"),
        (timedelta(minutes=-5), "just now"),  # a clock a little ahead
    ],
)
def test_how_long_ago(before, english):
    assert ago(NOW - before, "en", NOW) == english


def test_icons_come_from_the_team_apps_set():
    drawn = str(icons.svg("call"))

    assert drawn.startswith('<svg class="ic" viewBox="0 -960 960 960" aria-hidden="true"')
    assert "<path d=" in drawn
    assert {"call", "chat", "flag", "info", "translate", "help"} <= icons.icon_paths().keys()
    with pytest.raises(KeyError):
        icons.svg("no_such_icon")
