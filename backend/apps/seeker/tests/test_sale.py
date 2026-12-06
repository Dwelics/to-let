"""Homes for sale (D-68): Buy on Find a home, the price in lakh and crore, the home's page and
card, Post a home's Sell (a plot has no rooms). TEST DATA ONLY: made-up homes."""

from __future__ import annotations

import pytest
from django.contrib.gis.geos import Point
from django.core.cache import cache
from django.test import Client

from apps.core.words import big_money
from apps.listings.models import Bhk, HomeType, ListingType, PublicationState
from apps.listings.tests.factories import make_home, make_listing_in
from apps.posting import service
from apps.posting.models import Relation
from apps.posting.tests.helpers import basics, make_area, person, signed_in
from apps.seeker import search

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh_cache():
    cache.clear()
    yield
    cache.clear()


def for_sale(price: int, bhk=Bhk.BHK2, **fields):
    return make_listing_in(
        PublicationState.PUBLISHED,
        home=make_home(bhk=bhk, location=Point(77.6387, 12.9116, srid=4326)),
        listing_type=ListingType.SALE,
        rent_amount=None,
        deposit_amount=None,
        sale_amount=price,
        tenant_types=None,
        **fields,
    )


def test_big_prices_read_as_people_say_them():
    assert big_money(78_00_000, "en") == "₹78 lakh"
    assert big_money(1_35_00_000, "en") == "₹1.35 crore"
    assert big_money(2_40_00_000, "kn") == "₹2.4 ಕೋಟಿ"
    assert big_money(85_50_000, "en") == "₹85.5 lakh"


def test_buy_shows_only_homes_for_sale_up_to_the_price():
    cheap = for_sale(60_00_000)
    dear = for_sale(1_80_00_000)
    make_listing_in(PublicationState.PUBLISHED)  # a home to rent
    s = search.Search.from_query({"type": "sale", "max": "10000000"})
    assert list(s.homes()) == [cheap]
    assert dear not in s.homes()
    assert s.summary("en") == "Any size · Sale up to ₹1 crore"


def test_a_home_for_sale_shows_its_price_and_no_move_in_total():
    listing = for_sale(78_00_000)
    page = Client().get(f"/homes/{listing.public_id}/").content.decode()
    assert "₹78 lakh" in page
    assert "For sale" in page
    assert "Talk to the owner about the price" in page
    assert "Total to move in" not in page
    cards = Client().get("/homes/?type=sale").content.decode()
    assert "₹78 lakh" in cards
    assert "Talk to the owner about the price" in cards


def test_find_a_home_offers_rent_lease_and_sale():
    page = Client().get("/find/").content.decode()
    assert "Rent, lease or buy?" in page
    assert 'name="type" value="sale"' in page
    assert "Price up to" in page
    assert "₹1 crore" in page


def test_an_owner_sells_a_flat_and_its_price_is_kept():
    make_area()
    post = service.start(
        person(), basics(Relation.OWNER, listing_type=ListingType.SALE, amount=95_00_000)
    )
    listing = post.listing
    assert (listing.sale_amount, listing.rent_amount, listing.deposit_amount) == (
        95_00_000,
        None,
        None,
    )


def test_a_price_above_100_crore_is_a_typing_slip_and_a_rent_above_1_crore_too():
    assert service.check_basics(basics(listing_type=ListingType.SALE, amount=1_00_00_00_001)) == {
        "amount": "amount"
    }
    assert service.check_basics(basics(listing_type=ListingType.SALE, amount=5_00_00_000)) == {}
    assert service.check_basics(basics(amount=2_00_00_000)) == {"amount": "amount"}


def test_a_plot_has_no_rooms_even_when_the_page_sent_none():
    make_area()
    user = person()
    answer = signed_in(user).post(
        "/post/new/?as=owner",
        {
            "as": "owner",
            "home_type": "plot",
            "listing_type": "sale",
            "amount": "6000000",
            "free": "now",
            "lat": "12.9116",
            "lng": "77.6387",
        },
    )
    assert answer.status_code == 303
    home = user.posts.get().listing.home
    assert (home.home_type, home.bhk) == (HomeType.PLOT, Bhk.NONE)


def test_the_basics_page_offers_sell_villa_and_plot():
    make_area()
    page = signed_in(person()).get("/post/new/?as=owner").content.decode()
    assert 'id="lt-sale"' in page
    assert ">Sell<" in page
    assert 'id="ht-plot"' in page
    assert 'id="ht-villa"' in page
