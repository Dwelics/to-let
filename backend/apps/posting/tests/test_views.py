"""Post a home, the pages (ADR-0011): who are you, the phone code, the basics, the video, Send,
and where the post stands. TEST DATA ONLY."""

from __future__ import annotations

import json
import re

import pytest
from django.test import Client

from apps.accounts.otp import MemoryOtpSender
from apps.listings.models import Listing, PublicationState, Source
from apps.ops.roles import REVIEWER
from apps.ops.tests.factories import make_staff
from apps.posting import service
from apps.posting.models import Contributor, Post, Relation, Standing
from apps.posting.tests.helpers import (
    LAT,
    LNG,
    OWNER_PHONE,
    add_photos,
    owner_post,
    person,
    sent_shared,
    shared_post,
    signed_in,
)
from apps.posting.views import stage_of

pytestmark = pytest.mark.django_db

FORM = {
    "home_type": "apartment",
    "bhk": "2bhk",
    "listing_type": "rent",
    "amount": "18,000",
    "deposit": "50000",
    "free": "now",
    "lat": str(LAT),
    "lng": str(LNG),
}


def text(response) -> str:
    return response.content.decode()


# --- /post/: who are you ------------------------------------------------------------------------


def test_the_start_page_offers_three_ways_to_post():
    response = Client().get("/post/")

    body = text(response)
    assert response.status_code == 200
    assert re.findall(r'data-as="(\w+)"', body) == ["owner", "tenant", "neighbour"]
    assert 'href="/post/phone/?as=tenant"' in body  # not signed in: the phone code first
    assert 'href="/post/" aria-current="page" data-tab="post"' in body
    assert "private" in response["Cache-Control"]


def test_signed_in_the_start_page_goes_straight_to_the_basics_and_lists_my_posts(area):
    poster = person()
    post = sent_shared(user=poster)
    Contributor.objects.filter(user=poster).update(extra_numbers=3)

    body = text(signed_in(poster).get("/post/"))

    assert 'href="/post/new/?as=owner"' in body
    assert f'href="/post/{post.listing.public_id}/" data-stage="owner"' in body
    assert "2 BHK in HSR Sector 2" in body
    assert "Waiting for the owner" in body


# --- The phone code ------------------------------------------------------------------------------


def test_in_demo_mode_the_phone_page_says_any_number_works(area, settings):
    settings.DEMO_MODE = True
    demo = Client().get("/post/phone/?as=neighbour").content.decode()
    settings.DEMO_MODE = False
    real = Client().get("/post/phone/?as=neighbour").content.decode()

    assert "data-demo-hint" in demo
    assert "No SMS is sent" in demo
    assert "data-demo-hint" not in real


def test_the_phone_code_signs_the_poster_in_then_asks_the_basics():
    client = Client()
    assert client.get("/post/new/?as=tenant")["Location"] == "/post/phone/?as=tenant"

    sent = client.post("/post/phone/?as=tenant", {"phone": "9811122233"})
    assert (sent.status_code, sent["Location"]) == (303, "/post/code/?as=tenant")
    page = text(client.get(sent["Location"]))
    notice = re.search(r'name="notice" value="([^"]*)"', page).group(1)
    signed = client.post(
        "/post/code/?as=tenant", {"code": MemoryOtpSender.outbox[-1].code, "notice": notice}
    )

    assert (signed.status_code, signed["Location"]) == (303, "/post/new/?as=tenant")
    assert client.get("/post/new/?as=tenant").status_code == 200


# --- /post/new/: the basics ----------------------------------------------------------------------


def test_the_basics_make_a_draft_then_the_video(area):
    poster = person()

    made = signed_in(poster).post("/post/new/?as=owner", FORM)

    post = Post.objects.get(poster=poster)
    assert (made.status_code, made["Location"]) == (303, f"/post/{post.listing.public_id}/video/")
    listing = post.listing
    assert (listing.rent_amount, listing.deposit_amount) == (18000, 50000)
    assert listing.source == Source.OWNER_SELF
    assert listing.publication_state == PublicationState.DRAFT


def test_wrong_basics_come_back_with_the_reasons(area):
    response = signed_in(person()).post("/post/new/?as=owner", {**FORM, "amount": ""})

    assert response.status_code == 400
    assert "Type the amount in rupees." in text(response)
    assert not Post.objects.exists()


def test_a_place_outside_india_is_said(area):
    # Dubai (D-69: any place in India is fine; farther than 150 km from all of them is not).
    response = signed_in(person()).post(
        "/post/new/?as=owner", {**FORM, "lat": "25.2", "lng": "55.27"}
    )

    assert response.status_code == 400
    assert "We could not find this place in India." in text(response)


def test_a_blocked_person_is_told_why_they_cannot_post(area):
    blocked = person()
    Contributor.objects.create(user=blocked, standing=Standing.BLOCKED)

    response = signed_in(blocked).get("/post/new/?as=owner")

    assert response.status_code == 403
    assert "because of homes that were not real" in text(response)


def test_the_team_posts_from_their_own_app_not_here(area):
    client = Client()
    client.force_login(make_staff(REVIEWER))

    response = client.get("/post/new/?as=owner")

    assert response["Location"] == "/post/phone/?as=owner"  # a staff session is not a poster


# --- Only the poster sees their post -------------------------------------------------------------


def test_only_the_poster_sees_their_post(area):
    post = owner_post()
    public_id = post.listing.public_id

    for client in (Client(), signed_in(person())):
        for page in ("video/", "finish/", ""):
            assert client.get(f"/post/{public_id}/{page}").status_code == 404
    assert signed_in(post.poster).get(f"/post/{public_id}/video/").status_code == 200


def test_the_video_page_asks_a_neighbour_for_the_board_too(area):
    poster = person()
    post = service.start(poster, service.Basics(**{**_basics(), "relation": Relation.NEIGHBOUR}))

    body = text(signed_in(poster).get(f"/post/{post.listing.public_id}/video/"))

    assert "data-recorder" in body
    assert 'data-board-needed="1"' in body


def _basics() -> dict:
    return {
        "relation": Relation.OWNER,
        "home_type": "apartment",
        "bhk": "2bhk",
        "listing_type": "rent",
        "amount": 18000,
        "lat": LAT,
        "lng": LNG,
    }


def test_a_file_is_started_with_a_signed_address(area):
    post = owner_post()
    client = signed_in(post.poster)
    url = f"/post/{post.listing.public_id}/media/"

    def start(**body):
        return client.post(url, json.dumps(body), content_type="application/json")

    started = start(kind="clip", content_type="video/mp4", size=12345)
    assert started.status_code == 201
    assert started.json()["method"] == "PUT"
    assert started.json()["url"].startswith("http")
    assert start(kind="board_photo", content_type="image/jpeg", size=100).status_code == 403
    assert start(kind="voice_note", content_type="audio/webm", size=100).status_code == 403
    assert client.post(url, "{not json", content_type="application/json").status_code == 400


def test_a_neighbour_adds_the_boards_photo(area):
    post = shared_post(Relation.NEIGHBOUR)
    client = signed_in(post.poster)

    started = client.post(
        f"/post/{post.listing.public_id}/media/",
        json.dumps({"kind": "board_photo", "content_type": "image/jpeg", "size": 100}),
        content_type="application/json",
    )

    assert started.status_code == 201


# --- Send -----------------------------------------------------------------------------------------


def test_the_owner_sends_and_their_home_is_shown(area):
    post = owner_post()
    client = signed_in(post.poster)
    public_id = post.listing.public_id

    sent = client.post(f"/post/{public_id}/finish/", {"show_number": "yes", "weekly": "yes"})

    assert (sent.status_code, sent["Location"]) == (303, f"/post/{public_id}/")
    # The page answered at once; the photos and checks run in a job (D-68): run it here.
    assert Listing.objects.get(pk=post.listing_id).publication_state == PublicationState.DRAFT
    service.advance_safely(post)
    assert Listing.objects.get(pk=post.listing_id).publication_state == PublicationState.PUBLISHED
    status = text(client.get(f"/post/{public_id}/"))
    assert 'data-stage="shown"' in status
    assert f'href="/homes/{public_id}/" data-see-home' in status
    assert client.get(f"/post/{public_id}/finish/")["Location"] == f"/post/{public_id}/"


def test_a_shared_home_takes_the_owners_number_then_shows_the_code(area, settings):
    settings.WHATSAPP_PUBLIC_NUMBER = "+918000000000"
    poster = person()
    post = service.start(poster, service.Basics(**{**_basics(), "relation": Relation.TENANT}))
    add_photos(post)
    client = signed_in(poster)
    public_id = post.listing.public_id

    sent = client.post(f"/post/{public_id}/finish/", {"owner_phone": OWNER_PHONE})

    assert sent.status_code == 303
    post.refresh_from_db()
    body = text(client.get(f"/post/{public_id}/"))
    assert 'data-stage="owner"' in body
    assert post.code in body
    assert f'href="https://wa.me/91{OWNER_PHONE}?text=' in body
    assert "wa.me/918000000000%3Ftext%3DYES%2520" in body  # our number, to say yes
    assert "data-demo-phone" not in body  # demo mode only
    assert '<meta http-equiv="refresh"' in body

    settings.DEMO_MODE = True
    assert f'href="/demo/phone/?home={public_id}" data-demo-phone' in text(
        client.get(f"/post/{public_id}/")
    )


def test_a_wrong_owner_number_is_said_and_nothing_is_sent(area):
    poster = person()
    post = service.start(poster, service.Basics(**{**_basics(), "relation": Relation.TENANT}))
    add_photos(post)

    response = signed_in(poster).post(
        f"/post/{post.listing.public_id}/finish/", {"owner_phone": "12345"}
    )

    assert response.status_code == 400
    assert "Type a 10-digit mobile number." in text(response)
    assert Post.objects.get(pk=post.pk).sent_at is None


def test_send_without_the_video_says_what_is_missing(area):
    poster = person()
    post = service.start(poster, service.Basics(**_basics()))

    response = signed_in(poster).post(f"/post/{post.listing.public_id}/finish/", {})

    assert response.status_code == 400
    assert "Record the video first." in text(response)
    assert Post.objects.get(pk=post.pk).sent_at is None


# --- Where a post stands -------------------------------------------------------------------------


def test_each_stage_has_its_word(area):
    draft = owner_post()
    assert stage_of(draft) == "draft"

    waiting = sent_shared()
    assert stage_of(waiting) == "owner"

    service.answer_from_button(waiting, "not_mine")
    waiting.refresh_from_db()
    waiting.listing.refresh_from_db()
    assert stage_of(waiting) == "owner_not_mine"

    checked = owner_post()
    Contributor.objects.filter(user=checked.poster).update(standing=Standing.CHECKED)
    service.send(checked)
    checked.listing.refresh_from_db()
    assert stage_of(checked) == "person"
