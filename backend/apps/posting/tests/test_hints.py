"""Amounts to tap on Post a home (D-67): the usual rent for the size here, then the deposit as
months of it. From the homes shown now when there are enough, else our estimates [E]."""

from __future__ import annotations

import html
import json
import re

import pytest

from apps.listings.models import Bhk, PublicationState
from apps.listings.tests.factories import make_home, make_listing_in, make_locality
from apps.posting import hints
from apps.posting.tests.helpers import person, signed_in

pytestmark = pytest.mark.django_db


def test_amounts_are_rounded_the_way_owners_say_them():
    assert hints.rounded(17_340, "rent") == 17_500  # ₹500 steps under ₹20,000
    assert hints.rounded(26_600, "rent") == 27_000  # ₹1,000 steps from ₹20,000
    assert hints.rounded(13_20_000, "lease") == 13_00_000  # ₹50,000 steps for a lease
    assert hints.rounded(10, "rent") == 500  # never ₹0


def test_with_no_homes_yet_the_amounts_are_our_estimates_around_the_middle():
    found = hints.hints()

    assert found["months"] == [2, 3, 5, 6, 10]
    assert found["rent"][""]["2bhk"] == [22_000, 24_000, 27_000, 30_000, 34_000]
    assert found["lease"][""]["2bhk"][2] == 14_00_000
    assert set(found["rent"][""]) == {"1rk", "1bhk", "2bhk", "3bhk", "4bhk_plus"}


def shown_in(locality, rent: int, state=PublicationState.PUBLISHED):
    home = make_home(locality=locality, bhk=Bhk.BHK2)
    return make_listing_in(state, home=home, rent_amount=rent)


def test_three_shown_homes_of_a_size_in_an_area_set_its_usual_rent():
    area = make_locality()
    for rent in (30_000, 32_000, 34_000):
        shown_in(area, rent)

    found = hints.hints()

    assert found["rent"][area.slug]["2bhk"] == [26_000, 29_000, 32_000, 35_000, 40_000]
    assert found["rent"][""]["2bhk"] == [26_000, 29_000, 32_000, 35_000, 40_000]  # all areas
    assert found["rent"][""]["1bhk"] == [13_500, 15_500, 17_000, 18_500, 21_000]  # estimate


def test_two_homes_are_not_enough_and_hidden_homes_never_count():
    area = make_locality()
    shown_in(area, 90_000)
    shown_in(area, 90_000)
    for _ in range(3):
        shown_in(area, 90_000, PublicationState.REMOVED)

    found = hints.hints()

    assert found["rent"][""]["2bhk"] == [22_000, 24_000, 27_000, 30_000, 34_000]
    assert area.slug not in found["rent"]


def test_the_basics_page_asks_one_question_a_screen_with_the_amounts_to_tap(area):
    page = signed_in(person()).get("/post/new/?as=neighbour").content.decode()

    for slide in ("place", "home", "money", "deposit", "who", "free"):
        assert f'data-slide="{slide}"' in page
    assert "data-amount-chips" in page
    assert "data-deposit-chips" in page
    assert "Hi! 6 quick taps and we are done." in page  # the guide
    found = re.search(r'data-hints="([^"]+)"', page)
    assert json.loads(html.unescape(found.group(1)))["rent"][""]["2bhk"][2] == 27_000
    lines = json.loads(html.unescape(re.search(r'data-lines="([^"]+)"', page).group(1)))
    assert lines["free"] == "Last one! When can people move in?"
