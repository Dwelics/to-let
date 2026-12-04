"""Watch at "/", saved homes and sharing (ADR-0010 D-53, D-54), and the friendly error pages."""

from __future__ import annotations

import pytest
from django.test import Client

from apps.core.ids import PUBLIC_ID_ALPHABET
from apps.core.money import group
from apps.listings.models import PublicationState, Source
from apps.listings.tests.factories import make_lister, make_listing_in
from apps.seeker import saved
from apps.seeker.saved import COOKIE, MAX_SAVED

pytestmark = pytest.mark.django_db


def shown(**fields):
    return make_listing_in(PublicationState.PUBLISHED, **fields)


def text(response) -> str:
    return response.content.decode()


# --- Watch -----------------------------------------------------------------------------------


def test_watch_shows_one_reel_per_shown_home_with_the_facts_that_decide():
    home = shown(rent_amount=22000, deposit_amount=132000)

    page = Client().get("/")
    html = text(page)

    assert page.status_code == 200
    assert f'id="h-{home.public_id}"' in html
    assert "22,000" in html
    assert group(home.upfront_cost().known_total) in html  # the total to move in
    assert f'href="/homes/{home.public_id}/"' in html
    assert f"/homes/{home.public_id}/contact/" in html or 'href="#help"' in html


def test_watch_without_a_matching_home_offers_to_tell_when_one_comes():
    page = Client().get("/")

    assert page.status_code == 200
    assert "Tell me when one comes" in text(page)


def test_watch_takes_the_same_choices_as_the_list():
    rent = shown(rent_amount=15000)
    lease = shown(listing_type="lease", rent_amount=None, lease_amount=800000)

    html = text(Client().get("/?type=lease"))

    assert f'id="h-{lease.public_id}"' in html
    assert f'id="h-{rent.public_id}"' not in html


def test_watch_shows_eight_homes_a_page_and_then_the_next_page():
    for n in range(9):
        shown(rent_amount=10000 + n)

    first = text(Client().get("/"))
    second = text(Client().get("/?page=2"))

    assert first.count("data-reel ") == 8
    assert "page=2" in first
    assert second.count("data-reel ") == 1
    assert "That&#x27;s every home for this search" in second or "every home" in second


def test_a_demo_home_is_marked_on_its_reel_only_in_demo_mode(settings):
    sample = shown(source=Source.DEMO)

    settings.DEMO_MODE = False
    assert f'id="h-{sample.public_id}"' not in text(Client().get("/"))

    settings.DEMO_MODE = True
    html = text(Client().get("/"))
    assert f'id="h-{sample.public_id}"' in html
    assert 'class="tag demo"' in html
    assert 'class="ribbon"' in html


def test_watch_runs_only_its_own_script_and_may_fetch_only_our_own_address():
    shown()

    page = Client().get("/")
    policy = page["Content-Security-Policy"]

    assert "script-src 'self'" in policy
    assert "connect-src 'self'" in policy
    assert "'unsafe-inline'" not in policy
    assert '<script src="/static/seeker/reels.js" defer></script>' in text(page)


def test_watch_never_shows_the_owner_the_number_or_the_address():
    lister = make_lister(display_name="Ramesh Kumar", phone="9876501234")
    home = shown(lister=lister)

    html = text(Client().get("/"))

    assert "Ramesh Kumar" not in html
    assert "9876501234" not in html
    if home.home.address:
        assert home.home.address not in html


def test_the_filter_pill_comes_back_to_watch():
    html = text(Client().get("/find/?view=watch"))

    assert 'action="/"' in html


# --- Saved homes -------------------------------------------------------------------------------


def test_save_without_the_script_returns_to_the_page_and_lists_the_home():
    home = shown()
    client = Client()

    response = client.post(f"/saved/{home.public_id}/", {"next": "/?type=rent"})

    assert response.status_code == 302
    assert response["Location"] == "/?type=rent"
    assert COOKIE in response.cookies
    assert response.cookies[COOKIE]["httponly"]
    assert response.cookies[COOKIE]["samesite"] == "Lax"
    assert f'href="/homes/{home.public_id}/"' in text(client.get("/saved/"))


def test_save_with_the_script_answers_json_and_a_second_tap_takes_it_out():
    home = shown()
    client = Client()

    first = client.post(f"/saved/{home.public_id}/", HTTP_ACCEPT="application/json")
    second = client.post(f"/saved/{home.public_id}/", HTTP_ACCEPT="application/json")

    assert first.json() == {"saved": True}
    assert second.json() == {"saved": False}
    assert "saved homes yet" in text(client.get("/saved/"))


def test_a_home_not_shown_now_cannot_be_saved():
    hidden = make_listing_in(PublicationState.SUBMITTED)

    answer = Client().post(f"/saved/{hidden.public_id}/", HTTP_ACCEPT="application/json")

    assert answer.json() == {"saved": False}


def test_a_saved_home_no_longer_shown_says_so_and_can_be_removed():
    home = shown()
    client = Client()
    client.post(f"/saved/{home.public_id}/")
    home.publication_state = PublicationState.EXPIRED
    home.save(update_fields=["publication_state"])

    html = text(client.get("/saved/"))

    assert "This home is not shown now" in html
    assert f'action="/saved/{home.public_id}/"' in html


def test_a_changed_cookie_is_ignored():
    home = shown()
    client = Client()
    client.cookies[COOKIE] = home.public_id  # not signed by us

    assert "saved homes yet" in text(client.get("/saved/"))


def test_at_most_fifty_homes_are_kept_and_the_oldest_goes():
    letters = PUBLIC_ID_ALPHABET
    known = [(letters[n % len(letters)] + letters[n // len(letters)]) * 5 for n in range(MAX_SAVED)]
    new = letters[-10:]

    kept, now_saved = saved.toggle(known, new, may_add=True)

    assert now_saved
    assert kept[0] == new
    assert len(kept) == MAX_SAVED
    assert known[-1] not in kept  # the oldest went


def test_save_needs_the_forms_safety_token():
    home = shown()

    response = Client(enforce_csrf_checks=True).post(f"/saved/{home.public_id}/")

    assert response.status_code == 403
    assert "Please try again" in text(response)


def test_a_homes_page_offers_save_and_share_on_whatsapp():
    home = shown()

    html = text(Client().get(f"/homes/{home.public_id}/"))

    assert f'action="/saved/{home.public_id}/"' in html
    assert "https://wa.me/?text=" in html
    assert f"%2Fhomes%2F{home.public_id}%2F" in html


# --- Friendly error pages ------------------------------------------------------------------------


def test_an_unknown_address_gets_the_friendly_page_and_the_api_keeps_json():
    page = Client().get("/no-such-page/")
    api = Client().get("/api/v1/no-such-thing/")

    assert page.status_code == 404
    assert "We can&#x27;t find this page" in text(page) or "find this page" in text(page)
    assert 'href="/"' in text(page)
    assert api.status_code == 404
    assert api.json() == {"error": "not_found"}


def test_the_not_shown_page_leads_to_the_homes_free_now():
    html = text(Client().get("/homes/abcdefghjkmn/"))

    assert "See homes free now" in html
    assert 'href="/"' in html
