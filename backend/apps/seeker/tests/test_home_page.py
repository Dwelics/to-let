"""A home's page for seekers (P4-I01, ADR-0009, the F2-04/F2-05 designs). TEST DATA ONLY."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from apps.core.words import deck
from apps.listings.models import (
    AvailabilityState,
    ConfirmationSource,
    Listing,
    ListingType,
    PublicationState,
    VerificationLevel,
)
from apps.listings.tests.factories import (
    HSR_POINT,
    make_home,
    make_lister,
    make_listing_in,
    make_locality,
)
from apps.media.models import ListingMedia, MediaKind, MediaStatus
from apps.media.tests.factories import make_media
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord
from apps.seeker import area_map

pytestmark = pytest.mark.django_db

PUBLISHED = PublicationState.PUBLISHED


@pytest.fixture(autouse=True)
def _fresh_cache():
    cache.clear()  # the reused photo links live in the cache
    yield
    cache.clear()


def shown(**fields) -> Listing:
    """A home seekers may see: published, free, confirmed just now, 3 photos (rows only)."""
    values = {"rent_amount": 22000, "deposit_amount": 132000}
    values.update(fields)
    return make_listing_in(PUBLISHED, **values)


def allow(listing: Listing, *purposes: str) -> None:
    for purpose in purposes:
        ConsentRecord.objects.create(
            lister_id=listing.lister_id,
            listing=listing,
            purpose=purpose,
            method=ConsentMethod.VERBAL_PHONE,
            notice_version="test-v1",
        )


def page(listing_or_id, client: Client | None = None, **headers):
    public_id = getattr(listing_or_id, "public_id", listing_or_id)
    return (client or Client()).get(f"/homes/{public_id}/", **headers)


def text(response) -> str:
    return response.content.decode()


def main_buttons(body: str) -> list[str]:
    return re.findall(r"<a [^>]*data-main[^>]*>.*?</a>", body, flags=re.S)


# --- What the page says ---------------------------------------------------------------------


def test_the_facts_come_first_in_the_seekers_words():
    listing = shown(maintenance_amount=1500, notice_period_months=2, lock_in_months=0)

    body = text(page(listing))

    for words in (
        "₹22,000 a month",
        "Deposit ₹1,32,000 · 6 months of rent",
        "Total to move in: ₹1,55,500",  # rent + deposit + maintenance
        "+ costs to ask the owner",  # the other one-time costs are not known
        "Free now",
        "Owner told our team it&#x27;s free · just now",
        "Owner · no broker fee",
        "Who can live here",
        "All costs",
        "2 months",
        "Ask owner",
    ):
        assert words in body, words
    assert body.index("₹22,000 a month") < body.index("Free now") < body.index("Who can live here")


def test_a_future_date_is_said_in_words_in_both_languages():
    in_a_month = timezone.localdate() + timedelta(days=30)
    listing = shown(availability_state=AvailabilityState.AVAILABLE_FROM, available_from=in_a_month)
    months_en = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    english = text(page(listing))
    kannada = text(page(listing, Client(), QUERY_STRING="lang=kn"))

    assert f"Free from {in_a_month.day} {months_en[in_a_month.month - 1]}" in english
    month_kn = deck()[f"fmt.month.{in_a_month.month}"]["kn"]
    assert f"{month_kn} {in_a_month.day}ರಿಂದ ಖಾಲಿ" in kannada


def test_a_date_already_passed_means_free_now():
    listing = shown(
        availability_state=AvailabilityState.AVAILABLE_FROM,
        available_from=timezone.localdate() - timedelta(days=3),
    )

    assert "Free now" in text(page(listing))


def test_a_lease_shows_its_amount_and_period_and_no_separate_deposit():
    listing = shown(
        listing_type=ListingType.LEASE,
        rent_amount=None,
        deposit_amount=None,
        lease_amount=500000,
        lease_term_months=11,
    )

    body = text(page(listing))

    assert "Lease: ₹5,00,000 for 11 months" in body
    assert "Lease amount (you get it back at the end)" in body
    assert "Deposit ₹" not in body
    assert "Deposit: ask owner" not in body


def test_who_lists_is_always_said_and_the_buttons_follow_it():
    broker = shown(lister_role="broker", brokerage_amount=15000)
    allow(broker, ConsentPurpose.CONTACT_CALL)
    caretaker = shown(lister_role="caretaker")
    allow(caretaker, ConsentPurpose.CONTACT_CALL)

    broker_page, caretaker_page = text(page(broker)), text(page(caretaker))

    assert "Broker · fee ₹15,000" in broker_page
    assert "Call broker" in main_buttons(broker_page)[0]
    assert "Total to move in: ₹1,69,000" in broker_page  # the fee counts (D-47)
    assert "Caretaker or family · no broker fee" in caretaker_page
    assert "Call caretaker" in main_buttons(caretaker_page)[0]


def test_only_the_channels_the_owner_allowed_get_a_button():
    nothing, call, whatsapp, both = shown(), shown(), shown(), shown()
    allow(call, ConsentPurpose.CONTACT_CALL)
    allow(whatsapp, ConsentPurpose.CONTACT_WHATSAPP)
    allow(both, ConsentPurpose.CONTACT_CALL, ConsentPurpose.CONTACT_WHATSAPP)

    pages = {name: text(page(x)) for name, x in locals().items() if isinstance(x, Listing)}

    assert all(len(main_buttons(body)) == 1 for body in pages.values())  # SC-1
    assert "Need help?" in main_buttons(pages["nothing"])[0]
    assert "Call owner" not in pages["nothing"]
    assert "Chat on WhatsApp" not in pages["nothing"]
    assert "Call owner" in main_buttons(pages["call"])[0]
    assert "Chat on WhatsApp" not in pages["call"]
    assert "Chat on WhatsApp" in main_buttons(pages["whatsapp"])[0]
    assert "Call owner" in main_buttons(pages["both"])[0]
    assert "Chat on WhatsApp" in pages["both"]


def test_a_withdrawn_consent_takes_its_button_away():
    listing = shown()
    allow(listing, ConsentPurpose.CONTACT_CALL)
    ConsentRecord.objects.filter(listing=listing).update(withdrawn_at=timezone.now())

    assert "Call owner" not in text(page(listing))


@pytest.mark.parametrize(
    ("source", "sentence", "meaning"),
    [
        ("owner_call", "Owner told our team it&#x27;s free", "The owner told us on"),
        ("owner_whatsapp", "Owner said it&#x27;s free on WhatsApp", "The owner told us on"),
        ("field_visit", "Our team visited and it was free", "Our team visited the home on"),
        (
            "seeker_outcome",
            "Someone who called says it&#x27;s free",
            "Someone who called the owner",
        ),
    ],
)
def test_the_trust_sentence_says_who_said_it_and_what_it_means(source, sentence, meaning):
    listing = shown(last_confirmed_source=source)

    body = text(page(listing))

    assert sentence in body
    assert meaning in body
    assert "We have not checked papers." in body  # D-08: the limits, every time


def test_nothing_is_said_about_papers_once_our_team_saw_one():
    listing = shown(verification_level=VerificationLevel.DOCUMENT_CHECKED)

    assert "papers" not in text(page(listing))


def test_an_answer_six_days_old_turns_the_sentence_amber():
    listing = shown(last_confirmed_at=timezone.now() - timedelta(days=6, hours=1))

    body = text(page(listing))

    assert 'class="box trust warn"' in body
    assert "6 days ago" in body


# --- Which homes answer --------------------------------------------------------------------


@pytest.mark.parametrize(
    "state",
    [
        PublicationState.DRAFT,
        PublicationState.SUBMITTED,
        PublicationState.IN_REVIEW,
        PublicationState.NEEDS_CORRECTION,
        PublicationState.REJECTED,
        PublicationState.PAUSED,
        PublicationState.EXPIRED,
        PublicationState.CLOSED_RENTED,
        PublicationState.REMOVED,
    ],
)
def test_a_home_seekers_may_not_see_gets_the_not_shown_page(state):
    listing = make_listing_in(state, rent_amount=22000)

    response = page(listing)

    assert response.status_code == 404
    assert "This home is not shown now" in text(response)
    assert "22,000" not in text(response)


def test_an_answer_older_than_7_days_hides_the_home():
    old = shown(last_confirmed_at=timezone.now() - timedelta(days=7, minutes=1))
    unconfirmed = shown(availability_state=AvailabilityState.VERIFICATION_REQUIRED)

    assert page(old).status_code == 404
    assert page(unconfirmed).status_code == 404


def test_a_brokers_home_needs_a_known_fee():
    unknown = shown(lister_role="broker", brokerage_amount=None)
    none = shown(lister_role="broker", brokerage_amount=0)

    assert page(unknown).status_code == 404  # D-47
    assert page(none).status_code == 200
    assert "Broker · fee ₹0" in text(page(none))


def test_a_made_up_address_looks_the_same_as_a_hidden_home():
    hidden = make_listing_in(PublicationState.REMOVED, rent_amount=22000)

    made_up, removed = page("zzzzzzzzzz"), page(hidden)

    assert made_up.status_code == removed.status_code == 404
    assert text(made_up) == text(removed).replace(hidden.public_id, "zzzzzzzzzz")


# --- Privacy --------------------------------------------------------------------------------


def test_the_page_shows_no_personal_data_and_no_free_text():
    lister = make_lister(display_name="Ramesh Kumar", phone="9876501234")
    home = make_home(
        location=Point(77.638712, 12.911634, srid=4326),
        address="No. 42, 5th Cross, Sector 2",
        building_name="Lakshmi Nilaya",
        water_note="Water comes at 6 am",
    )
    listing = shown(
        lister=lister,
        home=home,
        field_note="Owner's son Suresh shows it",
        description="Call Ramesh on 98765 01234",
        rules_note="Ask for Mrs Rao",
        viewing_hours_note="After 6 pm, ring twice",
        other_charges_note="Gas line deposit",
    )
    board = make_media(listing, kind=MediaKind.BOARD_PHOTO)
    voice = make_media(listing, kind=MediaKind.VOICE_NOTE)
    photo = ListingMedia.objects.filter(listing=listing, kind=MediaKind.PHOTO).first()
    ListingMedia.objects.filter(pk=photo.pk).update(capture_gps="12.911634,77.638712")
    allow(listing, ConsentPurpose.CONTACT_CALL, ConsentPurpose.CONTACT_WHATSAPP)

    body = text(page(listing))

    for private in (
        "Ramesh",
        "9876501234",
        "98765 01234",
        "01234",
        "No. 42",
        "Lakshmi Nilaya",
        "Suresh",
        "Mrs Rao",
        "ring twice",
        "Water comes",
        "Gas line",
        "12.911634",
        "77.638712",
        board.public_id,
        voice.public_id,
        "private/",
    ):
        assert private not in body, private


def test_only_public_copies_of_shown_photos_are_linked():
    listing = shown()
    photos = list(ListingMedia.objects.filter(listing=listing, kind=MediaKind.PHOTO))
    failed = make_media(listing, status=MediaStatus.FAILED, failure_code="corrupt")

    body = text(page(listing))

    for photo in photos:
        assert f"public/media/{photo.public_id}/thumb.webp" in body
        assert f"public/media/{photo.public_id}/display.webp" in body
    assert failed.public_id not in body
    assert "1/3" in body
    assert "3 photos" in body


def test_withdrawing_the_media_consent_hides_our_teams_photos():
    listing = shown()
    ConsentRecord.objects.filter(listing=listing, purpose=ConsentPurpose.MEDIA_CAPTURE).update(
        withdrawn_at=timezone.now()
    )

    body = text(page(listing))

    assert "public/media/" not in body
    assert "No photos yet" in body
    assert 'property="og:image"' not in body


def test_a_video_plays_from_its_public_copy_without_loading_first():
    listing = shown()
    clip = make_media(listing, kind=MediaKind.CLIP, duration_seconds=100.4)

    body = text(page(listing))

    assert f"public/media/{clip.public_id}/clip.mp4" in body
    assert 'preload="none"' in body
    assert "Video · 1:40" in body


def test_each_copy_is_offered_with_its_real_width_so_a_phone_takes_the_small_one():
    listing = shown()
    ListingMedia.objects.filter(listing=listing).delete()
    make_media(listing, width=4000, height=3000)  # landscape: 720 x 540 and 1600 x 1200
    make_media(listing, width=3000, height=4000)  # standing: 540 x 720 and 1200 x 1600
    make_media(listing, width=600, height=400)  # small: never made bigger

    body = text(page(listing))

    # Only the width after each address (a random media id in an address may hold "55w" too).
    srcsets = re.findall(r'srcset="([^"]+)"', body)
    widths = [re.findall(r"\s(\d+)w(?:,|$)", srcset) for srcset in srcsets]
    assert widths == [["720", "1600"], ["540", "1200"], ["600", "600"]]
    # The slot is the screen minus the page's 2rem margin, so a 360 px phone at 2x needs ~650 px.
    assert 'sizes="(min-width: 60rem) 39rem, calc(100vw - 2rem)"' in body


def test_the_video_comes_after_the_money_and_shows_a_small_poster():
    listing = shown()
    clip = make_media(listing, kind=MediaKind.CLIP, duration_seconds=100.4)

    body = text(page(listing))

    poster = re.search(r'poster="([^"]+)"', body).group(1)
    assert f"public/media/{clip.public_id}/thumb.webp" in poster
    # F2-04: price first; a link under the photos jumps to the video.
    assert body.index("₹22,000 a month") < body.index("<video")
    assert '<a class="fact video-link" href="#video">' in body
    assert 'id="video"' in body


def test_the_same_photo_link_is_handed_out_again_so_the_phone_cache_works():
    listing = shown()

    first, again = text(page(listing)), text(page(listing))

    links = re.findall(r'src="([^"]+thumb\.webp[^"]*)"', first)
    assert links
    assert links == re.findall(r'src="([^"]+thumb\.webp[^"]*)"', again)
    assert "response-cache-control=private" in links[0]


def test_the_area_is_drawn_from_the_masked_point_never_the_pin():
    box = Polygon.from_bbox((77.62, 12.89, 77.66, 12.93))
    layout = make_locality(name="HSR Layout", boundary=MultiPolygon(box, srid=4326))
    sector = make_locality(
        name="HSR Sector 2",
        parent=layout,
        boundary=MultiPolygon(Polygon.from_bbox((77.63, 12.90, 77.65, 12.92)), srid=4326),
    )
    one = make_home(locality=sector, location=Point(77.6386, 12.9116, srid=4326))
    other = make_home(locality=sector, location=Point(77.6388, 12.9117, srid=4326))  # same cell
    one.refresh_from_db()
    other.refresh_from_db()

    drawing = area_map.draw(one)

    assert drawing is not None
    assert drawing.r == 360
    assert drawing.inner
    assert drawing == area_map.draw(other)  # two pins in one cell: the same drawing
    body = text(page(shown(home=one)))
    assert f'r="{drawing.r}"' in body
    assert "© OpenStreetMap contributors" in body


# --- Language, caching, headers -------------------------------------------------------------


def test_the_language_switch_is_remembered():
    listing = shown()
    client = Client()

    switched = page(listing, client, QUERY_STRING="lang=kn")
    later = page(listing, client)

    assert switched.cookies["lang"].value == "kn"
    assert switched.cookies["lang"]["httponly"]
    for response in (switched, later):
        assert '<html lang="kn" translate="no"' in text(response)
        assert "ತಿಂಗಳಿಗೆ ₹22,000" in text(response)
        assert f'href="/homes/{listing.public_id}/?lang=en"' in text(response)


def test_the_browsers_language_is_used_when_nothing_was_chosen():
    listing = shown()

    kannada = page(listing, HTTP_ACCEPT_LANGUAGE="kn-IN,kn;q=0.9,en;q=0.8")
    english = page(listing, HTTP_ACCEPT_LANGUAGE="hi-IN,hi;q=0.9")

    assert '<html lang="kn" translate="no"' in text(kannada)
    assert '<html lang="en" translate="no"' in text(english)
    assert "lang" not in kannada.cookies  # remembered only when chosen


def test_a_whatsapp_link_previews_the_home():
    listing = shown()
    cover = ListingMedia.objects.public().filter(listing=listing).first()

    body = text(page(listing))

    url = f"http://testserver/homes/{listing.public_id}/"
    assert f'<meta property="og:url" content="{url}">' in body
    assert f'<link rel="canonical" href="{url}">' in body
    title = re.search(r'og:title" content="([^"]+)"', body).group(1)
    assert title.startswith("1 BHK in ")
    assert title.endswith("₹22,000 a month")
    assert "Total to move in" in re.search(r'og:description" content="([^"]+)"', body).group(1)
    image = re.search(r'og:image" content="([^"]+)"', body).group(1)
    assert f"public/media/{cover.public_id}/thumb.webp" in image  # small: under 600 KB
    # WhatsApp reads the tags only in the first 300 KB of the page.
    assert body.index('property="og:image"') < 300_000


def test_the_page_runs_no_script_and_keeps_to_a_strict_policy(settings):
    settings.S3_PUBLIC_ENDPOINT_URL = "https://media.example.test/bucket"
    listing = shown()

    response = page(listing)
    policy = response["Content-Security-Policy"]
    rules = {p.split()[0]: p.split()[1:] for p in policy.split(";") if p.strip()}

    assert rules["default-src"] == ["'none'"]
    assert "script-src" not in rules  # = 'none'
    assert rules["img-src"] == ["'self'", "https://media.example.test"]
    assert rules["media-src"] == ["https://media.example.test"]
    assert rules["frame-ancestors"] == ["'none'"]
    assert rules["form-action"] == ["'self'"]  # Save, to our own address (ADR-0010 D-54)
    assert "<script" not in text(response)
    assert "style=" not in text(response)


def test_the_page_is_never_kept_stale():
    response = page(shown())

    assert response["Cache-Control"] == "no-cache"
    assert {"Cookie", "Accept-Language"} <= {v.strip() for v in response["Vary"].split(",")}


def test_only_reading_is_allowed():
    listing = shown()

    assert Client().head(f"/homes/{listing.public_id}/").status_code == 200
    assert Client().post(f"/homes/{listing.public_id}/").status_code == 405


def test_the_page_needs_few_queries(django_assert_max_num_queries):
    listing = shown()
    allow(listing, ConsentPurpose.CONTACT_CALL)

    with django_assert_max_num_queries(6):
        assert page(listing).status_code == 200


def test_every_word_the_seeker_code_names_is_in_the_deck():
    # CI has no docs/ (local only), so the shipped bundle is the reference here.
    used = set()
    for path in (Path(__file__).resolve().parent.parent).rglob("*.py"):
        if "tests" not in path.parts:
            used |= set(re.findall(r"""\bt\(\s*["']([a-z0-9_.]+)["']""", path.read_text("utf-8")))

    assert used, "the pattern found nothing: has the code changed?"
    assert not used - deck().keys()


def test_every_choice_the_page_may_show_has_its_words():
    from apps.listings.models import (
        Bhk,
        Furnishing,
        HomeType,
        KeysWith,
        TenantType,
        VisitTime,
        WaterSource,
    )

    keys = deck().keys()
    for prefix, choices in (
        ("choice.bhk", Bhk),
        ("choice.home_type", HomeType),
        ("choice.furnishing", Furnishing),
        ("choice.tenant_type", TenantType),
        ("choice.keys_with", KeysWith),
        ("choice.water_source", WaterSource),
        ("visit", VisitTime),
        ("trust", ConfirmationSource),
    ):
        assert all(f"{prefix}.{value}" in keys for value in choices.values), prefix


def test_a_home_with_unknown_facts_says_ask_owner_and_never_zero():
    home = make_home(location=HSR_POINT, water_sources=None)
    listing = shown(home=home, deposit_amount=None, tenant_types=None, pets_allowed=None)

    body = text(page(listing))

    assert "Deposit: ask owner" in body
    assert body.count("Ask owner") >= 5


def test_robots_txt_keeps_search_engines_to_the_homes(settings):
    settings.ADMIN_URL = "a-long-secret-address/"

    response = Client().get("/robots.txt")

    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/plain")
    body = text(response)
    assert "Disallow: /team/" in body
    assert "Disallow: /review/" in body
    assert "Disallow: /api/" in body
    # Homes may be read; only their phone-code steps may not (P4-I04).
    assert [line for line in body.splitlines() if "/homes/" in line] == [
        "Disallow: /homes/*/contact/"
    ]
    assert "secret" not in body  # the back office's address stays unknown
