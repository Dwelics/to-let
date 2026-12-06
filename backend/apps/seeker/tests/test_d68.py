"""The owner's 15 asks (D-68), the seeker's side: Bengaluru's areas and PIN codes, Near me, the
day/night switch, no browser auto-translate, the quiet foot, Chats, the questions typed for
WhatsApp, the eye (views) and Premium's mark. TEST DATA ONLY: made-up areas and homes."""

from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest
from django.contrib.gis.geos import Point
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.listings.models import ListingViewDay, PublicationState, TenantType
from apps.listings.tests.factories import make_home, make_listing_in, make_locality
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord
from apps.seeker import search, seen
from apps.seeker.models import ContactReveal

pytestmark = pytest.mark.django_db

PUBLISHED = PublicationState.PUBLISHED
BROWSER = {"HTTP_USER_AGENT": "Mozilla/5.0 (Linux; Android 14) Chrome/131 Mobile"}


@pytest.fixture(autouse=True)
def _fresh_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def kora():
    """Koramangala as Bengaluru's areas have it: a point and a PIN code, no drawn shape."""
    return make_locality(
        name="Koramangala",
        slug="koramangala-560095",
        name_kn="ಕೋರಮಂಗಲ",
        pincode="560095",
        kind="suburb",
        point=Point(77.6245, 12.9352, srid=4326),
    )


def home_at(lng, lat, locality=None, **fields):
    values = {"rent_amount": 22000, "deposit_amount": 132000, "tenant_types": [TenantType.FAMILY]}
    values.update(fields)
    where = {"locality": locality} if locality else {}
    return make_listing_in(
        PUBLISHED, home=make_home(location=Point(lng, lat, srid=4326), **where), **values
    )


def body(response) -> str:
    return response.content.decode()


# ---- Where: an area that is a point, a PIN code, near me ----------------------------------------
def test_an_area_that_is_a_point_shows_the_homes_around_it_nearest_first(kora):
    far_side = home_at(77.640, 12.935)  # ~1.7 km east
    next_door = home_at(77.626, 12.936)  # ~200 m
    too_far = home_at(77.70, 12.95)  # ~8 km
    found = list(search.Search(area=kora).homes())
    assert found == [next_door, far_side]
    assert too_far not in found


def test_a_pin_code_shows_the_homes_of_its_areas(kora):
    inside = home_at(77.6245, 12.9352, locality=kora)
    elsewhere = home_at(77.62, 12.93)
    s = search.Search.from_query({"type": "rent", "where": "560095"})
    assert s.pin == "560095"
    assert list(s.homes()) == [inside]
    assert elsewhere not in s.homes()


def test_typed_words_find_the_area_without_the_script(kora):
    s = search.Search.from_query({"type": "rent", "where": "kora"})
    assert s.area == kora
    assert s.summary("en").endswith("Koramangala")
    assert s.summary("kn").endswith("ಕೋರಮಂಗಲ")


def test_near_me_shows_homes_within_5_km_nearest_first_and_keeps_only_100_m_in_the_address():
    close = home_at(77.6250, 12.9350)
    farther = home_at(77.6500, 12.9350)
    away = home_at(77.75, 12.99)
    s = search.Search.from_query({"type": "rent", "near": "12.935212,77.624599"})
    assert s.params()["near"] == "12.935,77.625"
    assert list(s.homes()) == [close, farther]
    assert away not in s.homes()
    page = body(Client().get(f"/homes/?{s.query()}"))
    assert ("about" in page and "km away" in page) or "m away" in page


def test_nothing_near_offers_anywhere_in_bengaluru(kora):
    home_at(77.75, 12.99)
    page = body(Client().get("/homes/?type=rent&area=koramangala-560095"))
    assert "Anywhere in India: 1 home" in page
    assert "No homes in Koramangala yet" in page


def test_the_find_page_has_the_place_box_and_popular_cities(kora):
    make_locality(
        name="Bengaluru", slug="bengaluru-karnataka", kind="city", state="Karnataka",
        point=Point(77.5946, 12.9716, srid=4326),
    )  # fmt: skip
    page = body(Client().get("/find/"))
    assert 'data-area-pick data-mode="find"' in page
    assert "City, area or pincode" in page
    assert "Popular cities" in page
    assert "area=bengaluru-karnataka" in page
    assert "Find a home anywhere in India" in page


def test_the_areas_answer_while_typing_and_a_pin_code_first(kora):
    answer = json.loads(Client().get("/areas/?q=kora&lang=kn").content)
    first = answer["areas"][0]
    assert (first["slug"], first["label"]) == ("koramangala-560095", "ಕೋರಮಂಗಲ")
    assert "560095" in first["sub"]
    by_pin = json.loads(Client().get("/areas/?q=560095&lang=en").content)["areas"]
    assert by_pin[0] == {"pin": "560095", "label": "Pincode 560095", "sub": "1 area"}


def test_the_phones_place_names_its_area_or_says_it_is_outside(kora):
    found = json.loads(Client().get("/areas/here/?lat=12.936&lng=77.626").content)
    assert found["slug"] == "koramangala-560095"
    # Dubai: farther than 150 km from every place in India (D-69).
    outside = json.loads(Client().get("/areas/here/?lat=25.2&lng=55.27").content)
    assert outside["outside"] is True
    assert "India" in outside["words"]
    assert Client().get("/areas/here/?lat=x&lng=1").status_code == 400


# ---- The look: no auto-translate, day or night, the top bar, the foot ---------------------------
def test_pages_ask_browsers_not_to_translate_them():
    for url in ("/find/", "/", "/saved/"):
        page = body(Client().get(url))
        assert 'translate="no"' in page, url
        assert '<meta name="google" content="notranslate">' in page, url


def test_the_day_switch_is_remembered_and_drawn_by_the_server():
    client = Client()
    assert 'data-theme="dark"' in body(client.get("/find/"))
    answer = client.get("/find/?theme=light")
    assert answer.cookies["theme"].value == "light"
    assert 'data-theme="light"' in body(answer)
    page = body(client.get("/saved/"))
    assert 'data-theme="light"' in page
    assert "?theme=dark" in page  # the switch offers the night again


def test_the_top_bar_has_chats_and_no_around_and_the_foot_is_one_line():
    page = body(Client().get("/find/"))
    top = page[page.index('<header class="topbar">') : page.index("</header>")]
    assert "/chats/" in top
    assert "/around/" not in top
    foot = page[page.index('<footer class="site-foot"') :]
    foot = foot[: foot.index("</footer>")]
    assert 'class="foot-line"' in foot
    assert "/privacy/" in foot  # the law's pages stay
    assert "/grievance/" in foot
    assert "/saved/" not in foot
    assert "/post/" not in foot


# ---- Chats and the questions for WhatsApp ---------------------------------------------------
def seeker(phone="9876500001") -> User:
    return User.objects.create_user(username=f"seeker-{phone}", phone=phone)


def with_whatsapp(listing):
    for purpose in (ConsentPurpose.CONTACT_CALL, ConsentPurpose.CONTACT_WHATSAPP):
        ConsentRecord.objects.create(
            lister=listing.lister,
            listing=listing,
            purpose=purpose,
            method=ConsentMethod.VERBAL_PHONE,
            notice_version="test",
        )
    return listing


def test_the_number_page_types_the_three_questions_for_whatsapp():
    listing = with_whatsapp(home_at(77.6387, 12.9116))
    client = Client()
    client.force_login(seeker())
    page = body(client.get(f"/homes/{listing.public_id}/contact/?via=whatsapp"))
    asks = re.findall(r'class="chip ask-chip" href="(https://wa\.me/[^"]+)"', page)
    assert len(asks) == 3
    assert "Is%20it%20still%20free" in asks[0]
    assert "rent" in asks[1]
    assert "see%20it" in asks[2]


def test_chats_lists_the_owners_asked_for_newest_first():
    person = seeker()
    old = home_at(77.6387, 12.9116)
    new = home_at(77.6390, 12.9120)
    now = timezone.now()
    for listing, when in ((old, now - timedelta(days=2)), (new, now)):
        ContactReveal.objects.create(
            user=person, listing=listing, channel="whatsapp", day=when.date(), created_at=when
        )
    client = Client()
    client.force_login(person)
    page = body(client.get("/chats/"))
    assert page.index(new.public_id) < page.index(old.public_id)
    assert f"/homes/{new.public_id}/contact/?via=whatsapp" in page
    assert "Open a home and tap Chat" in body(Client().get("/chats/"))  # signed out


# ---- The eye, and Premium's mark --------------------------------------------------------------
def test_a_visit_counts_once_a_day_and_robots_do_not_count():
    listing = home_at(77.6387, 12.9116)
    client = Client(**BROWSER)
    client.get(f"/homes/{listing.public_id}/")
    page = body(client.get(f"/homes/{listing.public_id}/"))  # the same browser again
    assert seen.views_of([listing.pk]) == {listing.pk: 1}
    assert "1 view" in page
    Client(HTTP_USER_AGENT="WhatsApp/2.24 A").get(f"/homes/{listing.public_id}/")
    Client(HTTP_USER_AGENT="Googlebot/2.1").get(f"/homes/{listing.public_id}/")
    Client(**BROWSER).get(f"/homes/{listing.public_id}/")  # another person
    assert seen.views_of([listing.pk]) == {listing.pk: 2}
    assert ListingViewDay.objects.get(listing=listing).day == timezone.localdate()


def test_watch_counts_a_reel_seen_for_two_seconds():
    listing = home_at(77.6387, 12.9116)
    client = Client(**BROWSER)
    assert client.post(f"/homes/{listing.public_id}/seen/").status_code == 204
    client.post(f"/homes/{listing.public_id}/seen/")
    assert seen.views_of([listing.pk]) == {listing.pk: 1}


def test_a_featured_home_comes_first_and_is_marked_everywhere():
    plain = home_at(77.6387, 12.9116, last_confirmed_at=timezone.now())
    paid = home_at(
        77.6390,
        12.9120,
        last_confirmed_at=timezone.now() - timedelta(days=3),
        featured_until=timezone.now() + timedelta(days=7),
    )
    ended = home_at(77.6391, 12.9121, featured_until=timezone.now() - timedelta(days=1))
    assert next(iter(search.Search().homes())) == paid
    assert ended in search.Search().homes()
    results = body(Client().get("/homes/?type=rent"))
    assert results.count('class="tag featured"') == 1
    assert "Featured" in body(Client().get(f"/homes/{paid.public_id}/"))
    assert "Featured" not in body(Client().get(f"/homes/{plain.public_id}/"))


# ---- Any place in India (D-69) ------------------------------------------------------------------
def test_a_pincode_finds_homes_whose_poster_typed_it_anywhere_in_india():
    mumbai_home = home_at(72.8368, 19.1363)
    mumbai_home.home.pincode = "400053"
    mumbai_home.home.save(update_fields=["pincode"])
    s = search.Search.from_query({"type": "rent", "where": "400053"})
    assert list(s.homes()) == [mumbai_home]
    nothing = body(Client().get("/homes/?type=rent&pin=411001"))
    assert "No homes with pincode 411001 yet" in nothing
    assert "/tell-me/?" in nothing  # "tell me when one comes"


def test_any_valid_pincode_is_offered_even_with_no_area_for_it():
    answer = json.loads(Client().get("/areas/?q=411001&lang=en").content)["areas"]
    assert answer[0] == {
        "pin": "411001",
        "label": "Pincode 411001",
        "sub": "Homes with this pincode",
    }
    assert json.loads(Client().get("/areas/?q=999999&lang=en").content)["areas"] == []
