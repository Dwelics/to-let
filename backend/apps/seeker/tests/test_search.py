"""Search for seekers (P4-I02, ADR-0009 §2.9, the F2-01/F2-02/F2-03/F2-10 designs).
TEST DATA ONLY."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from apps.listings.models import Bhk, ListerRole, ListingType, PublicationState, TenantType
from apps.listings.tests.factories import make_home, make_listing_in, make_locality
from apps.seeker import search

pytestmark = pytest.mark.django_db

PUBLISHED = PublicationState.PUBLISHED


@pytest.fixture(autouse=True)
def _fresh_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def hsr():
    """HSR Layout with two sectors (made-up shapes)."""
    layout = make_locality(
        name="HSR Layout",
        slug="hsr-layout",
        boundary=MultiPolygon(Polygon.from_bbox((77.62, 12.89, 77.66, 12.93)), srid=4326),
    )
    one = make_locality(
        name="HSR Sector 1",
        slug="hsr-sector-1",
        parent=layout,
        boundary=MultiPolygon(Polygon.from_bbox((77.62, 12.89, 77.64, 12.91)), srid=4326),
    )
    two = make_locality(
        name="HSR Sector 2",
        slug="hsr-sector-2",
        parent=layout,
        boundary=MultiPolygon(Polygon.from_bbox((77.64, 12.91, 77.66, 12.93)), srid=4326),
    )
    return layout, one, two


def home(bhk=Bhk.BHK2, locality=None, point=(77.6387, 12.9116), **fields):
    values = {"rent_amount": 22000, "deposit_amount": 132000, "tenant_types": [TenantType.FAMILY]}
    values.update(fields)
    where = {"locality": locality} if locality else {}
    return make_listing_in(
        PUBLISHED, home=make_home(bhk=bhk, location=Point(*point, srid=4326), **where), **values
    )


def get(url: str, **headers):
    return Client().get(url, **headers)


def body(response) -> str:
    return response.content.decode()


def shown_ids(response) -> list[str]:
    return re.findall(r'href="/homes/([a-z0-9]{6,})/"', body(response))


# --- F2-01: the questions ---------------------------------------------------------------------


def test_the_start_asks_four_questions_in_a_form_that_needs_no_script():
    response = get("/find/")
    text = body(response)

    assert response.status_code == 200
    assert "Find a home anywhere in India" in text
    assert '<form id="find" class="find" method="get" action="/homes/">' in text
    # Where (D-68), rent or lease, how big, up to how much.
    assert text.count("data-input") == 4
    assert 'name="where"' in text  # a plain text box: the server reads the words (D-68)
    assert 'name="type" value="rent" checked' in text
    assert "₹25,000" in text  # the rent chips
    assert "₹10 lakh" in text  # the lease chips, in lakh
    policy = response["Content-Security-Policy"]
    assert "form-action 'self'" in policy
    # Our own small file only helps the place box; the form works without it.
    assert "script-src 'self'" in policy


def test_change_brings_back_the_choices_made():
    text = body(get("/find/?type=lease&bhk=3bhk&max=1000000&who=family"))

    assert 'name="type" value="lease" checked' in text
    assert 'name="bhk" value="3bhk" checked' in text
    assert 'name="max" value="1000000" checked' in text
    assert '<input type="hidden" name="who" value="family">' in text  # kept for the next search
    # One ticked chip per question: never two budgets at once. Count the inputs only, not words
    # such as "not checked" under the places around the area.
    assert len(re.findall(r"<input [^>]* checked>", text)) == 3


def test_more_choices_asks_deposit_only_for_rent():
    rent, lease = body(get("/find/more/?type=rent&bhk=2bhk")), body(get("/find/more/?type=lease"))

    assert "Deposit up to" in rent
    assert "Who will live there?" in rent
    assert "Deposit up to" not in lease
    assert "Who will live there?" in lease
    assert '<input type="hidden" name="bhk" value="2bhk">' in rent


# --- F2-02: the results -----------------------------------------------------------------------


def test_the_choices_combine():
    match = home(rent_amount=22000)
    too_dear = home(rent_amount=30000)
    too_small = home(bhk=Bhk.BHK1, rent_amount=15000)
    a_lease = home(listing_type=ListingType.LEASE, rent_amount=None, deposit_amount=None,
                   lease_amount=800000)  # fmt: skip

    ids = shown_ids(get("/homes/?type=rent&bhk=2bhk&max=25000"))

    assert ids == [match.public_id]
    assert {too_dear.public_id, too_small.public_id, a_lease.public_id}.isdisjoint(ids)
    assert set(shown_ids(get("/homes/?type=lease&max=1000000"))) == {a_lease.public_id}


def test_unknown_or_out_of_range_choices_mean_any():
    one, two = home(bhk=Bhk.BHK1), home(bhk=Bhk.BHK3)

    response = get("/homes/?type=boat&bhk=9bhk&max=123&deposit=x&who=aliens&area=nowhere&page=-4")

    assert response.status_code == 200
    assert set(shown_ids(response)) == {one.public_id, two.public_id}  # rent, any size


def test_a_rent_budget_left_checked_counts_as_any_for_a_lease():
    lease = home(listing_type=ListingType.LEASE, rent_amount=None, deposit_amount=None,
                 lease_amount=1500000)  # fmt: skip

    assert shown_ids(get("/homes/?type=lease&max=25000")) == [lease.public_id]


def test_a_choice_counts_only_what_we_know():
    known = home(deposit_amount=100000, tenant_types=[TenantType.FAMILY, TenantType.BACHELOR_MEN])
    unknown = home(deposit_amount=None, tenant_types=None)

    assert shown_ids(get("/homes/?deposit=100000")) == [known.public_id]
    assert shown_ids(get("/homes/?who=bachelor_men")) == [known.public_id]
    assert shown_ids(get("/homes/?who=bachelor_women")) == []
    assert set(shown_ids(get("/homes/"))) == {known.public_id, unknown.public_id}


def test_an_area_includes_its_parts(hsr):
    _layout, one, two = hsr
    in_one = home(locality=one, point=(77.63, 12.90))
    in_two = home(locality=two, point=(77.65, 12.92))

    assert shown_ids(get("/homes/?area=hsr-sector-1")) == [in_one.public_id]
    assert set(shown_ids(get("/homes/?area=hsr-layout"))) == {in_one.public_id, in_two.public_id}


def test_only_homes_seekers_may_see_and_the_newest_answer_first():
    now = timezone.now()
    older = home(last_confirmed_at=now - timedelta(days=5))
    newest = home(last_confirmed_at=now - timedelta(hours=1))
    home(last_confirmed_at=now - timedelta(days=8))  # too old: hidden
    home(lister_role=ListerRole.BROKER, brokerage_amount=None)  # a broker's fee unknown: hidden
    make_listing_in(PublicationState.IN_REVIEW)  # not shown by a reviewer yet

    assert shown_ids(get("/homes/")) == [newest.public_id, older.public_id]


def test_each_card_has_the_facts_that_decide():
    listing = home(rent_amount=22000, deposit_amount=132000, maintenance_amount=1500)

    text = body(get("/homes/?bhk=2bhk"))

    for words in ("1 home for you", "2 BHK · Rent", "₹22,000 a month", "Deposit ₹1,32,000",
                  "Total to move in: ₹1,55,500", "Free now", "Owner told our team it",
                  "Owner · no broker fee", "Family", "See details",
                  "We show only homes whose owner said"):  # fmt: skip
        assert words in text, words
    assert f'href="/homes/{listing.public_id}/"' in text
    assert "<script" not in text


def test_the_results_show_no_personal_data():
    listing = home()
    listing.description = "Call Ramesh on 9876500000"
    listing.save()

    text = body(get("/homes/"))

    assert listing.lister.display_name not in text
    assert "98765" not in text
    assert "Ramesh" not in text
    assert str(listing.home.location.x) not in text  # never the pin


def test_more_homes_come_page_by_page(monkeypatch):
    monkeypatch.setattr(search, "PER_PAGE", 2)
    made = [home() for _ in range(3)]

    first, second = get("/homes/"), get("/homes/?page=2")

    assert len(shown_ids(first)) == 2
    assert "Show more homes" in body(first)
    assert 'href="/homes/?type=rent&amp;page=2"' in body(first)
    assert len(shown_ids(second)) == 1
    assert "Show more homes" not in body(second)
    assert set(shown_ids(first) + shown_ids(second)) == {m.public_id for m in made}


def test_the_language_switch_keeps_the_search():
    home()

    text = body(get("/homes/?type=rent&bhk=2bhk"))

    assert 'href="/homes/?type=rent&amp;bhk=2bhk&amp;lang=kn"' in text
    kannada = body(get("/homes/?type=rent&bhk=2bhk&lang=kn"))
    assert "ನಿಮಗಾಗಿ 1 ಮನೆ" in kannada


def test_the_results_need_few_queries(django_assert_max_num_queries):
    for _ in range(5):
        home()
    with django_assert_max_num_queries(8):
        assert get("/homes/").status_code == 200


# --- F2-10: never a dead end ------------------------------------------------------------------


def test_no_match_says_why_and_offers_the_nearest_searches():
    home(rent_amount=19000)
    home(rent_amount=24000)
    home(bhk=Bhk.BHK1, rent_amount=12000)

    response = get("/homes/?type=rent&bhk=2bhk&max=15000")
    text = body(response)

    assert response.status_code == 200
    assert "No home matches right now" in text
    assert "No 2 BHK home up to ₹15,000 is free today." in text
    assert "Up to ₹20,000: 1 home" in text
    assert "Up to ₹25,000: 2 homes" in text
    assert "Any size: 1 home" in text
    # One main action: save the wish after the phone code (P4-I14).
    assert re.findall(r"<a [^>]*data-main[^>]*>", text) == [
        '<a class="btn btn-primary" href="/tell-me/?type=rent&amp;bhk=2bhk&amp;max=15000" '
        "data-main>"
    ]
    assert "Tell me when one comes" in text


def test_with_nothing_free_at_all_there_is_still_help():
    text = body(get("/homes/?bhk=4bhk_plus"))

    assert "No home with these choices is free today." in text
    assert "Try this:" not in text  # nothing to offer
    assert 'href="#help"' in text
    assert 'href="/tell-me/?type=rent&amp;bhk=4bhk_plus"' in text


# --- F2-03: the map ---------------------------------------------------------------------------


def test_the_map_counts_homes_per_cell_and_never_shows_a_pin(hsr):
    _layout, one, two = hsr
    a = home(locality=two, point=(77.6501, 12.9201))
    b = home(locality=two, point=(77.6502, 12.9202))  # the same ~500 m cell as a
    c = home(locality=one, point=(77.6301, 12.9001))

    response = get("/homes/map/")
    text = body(response)

    assert response.status_code == 200
    assert text.count('<circle class="spot"') == 2
    assert ">2 homes</text>" in text
    assert ">1 home</text>" in text
    assert 'href="/homes/?type=rent&amp;area=hsr-sector-2"' in text
    assert "HSR Sector 2: 2 homes" in text
    assert "HSR Sector 1: 1 home" in text
    assert "© OpenStreetMap contributors" in text
    assert "Circles show the area" in text
    for listing in (a, b, c):
        listing.home.refresh_from_db()
        assert str(listing.home.location.x) not in text  # the pin is never sent
    # The circles stand at the masked points (the cell's centre), never at a pin.
    c.home.refresh_from_db()
    centre = next(spot for spot, n, _l, _r in search.cells(search.Search().homes()) if n == 1)
    assert centre.equals_exact(c.home.public_point, tolerance=1e-9)
    assert not centre.equals_exact(c.home.location, tolerance=1e-6)


def test_close_cells_merge_into_one_circle_that_covers_them(hsr):
    _layout, one, two = hsr
    home(locality=two, point=(77.6500, 12.9200))
    home(locality=two, point=(77.6540, 12.9200))  # ~430 m east: another cell, merged
    far = home(locality=one, point=(77.6300, 12.9000))

    circles = search.cells(search.Search().homes())

    assert sorted(n for _c, n, _l, _r in circles) == [1, 2]
    merged = next(c for c in circles if c[1] == 2)
    assert merged[2].slug == "hsr-sector-2"
    assert merged[3] > 360  # wider than one cell's circle, so it still covers both
    assert next(c for c in circles if c[1] == 1)[3] == 360
    assert far.public_id


def test_the_map_with_no_home_is_the_no_match_page():
    assert "No home matches right now" in body(get("/homes/map/?bhk=4bhk_plus"))


def test_search_pages_run_no_script_and_are_never_kept_stale():
    home()
    for url in ("/find/", "/find/more/", "/homes/", "/homes/map/", "/homes/?bhk=4bhk_plus"):
        response = get(url)
        assert response["Cache-Control"] == "no-cache", url
        if url == "/find/":
            # The start's place box (D-68): our own one small file, and our own address only.
            policy = response["Content-Security-Policy"]
            assert "script-src 'self'" in policy
            assert "connect-src 'self'" in policy
            assert body(response).count("<script") == 1
            assert "seeker/area-pick" in body(response)
            continue
        assert "script-src" not in response["Content-Security-Policy"], url
        assert "<script" not in body(response), url
        assert Client().post(url).status_code == 405, url
