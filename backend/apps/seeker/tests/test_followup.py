"""What happened? (P4-I05): asked once after a seeker saw a home's number."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.listings.models import PublicationState, StateReason
from apps.listings.tests.factories import make_listing_in
from apps.seeker.models import CallOutcome, ContactReveal

pytestmark = pytest.mark.django_db


def text(response) -> str:
    return response.content.decode()


def seeker(n: int = 1) -> tuple[User, Client]:
    user = User.objects.create_user(username=f"caller-{n}", phone=f"98765000{n:02d}")
    client = Client()
    client.force_login(user)
    return user, client


def saw_number(user: User, listing, *, days_ago: float = 2) -> None:
    when = timezone.now() - timedelta(days=days_ago)
    ContactReveal.objects.create(
        user=user, listing=listing, channel="call", day=timezone.localdate(when), created_at=when
    )


def test_a_day_after_a_call_the_seekers_pages_ask_what_happened():
    listing = make_listing_in(PublicationState.PUBLISHED)
    user, client = seeker()

    saw_number(user, listing, days_ago=0.5)
    assert "What happened?" not in text(client.get("/find/"))  # not before a day

    saw_number(user, make_listing_in(PublicationState.PUBLISHED), days_ago=2)
    page = text(client.get("/find/"))
    assert "You called about a home. What happened?" in page
    assert 'href="/me/called/"' in page


def test_one_tap_records_the_answer_once_and_tells_the_lifecycle():
    listing = make_listing_in(PublicationState.PUBLISHED)
    user, client = seeker()
    saw_number(user, listing)

    page = text(client.get("/me/called/"))
    assert "It was free" in page
    assert f'action="/me/called/{listing.public_id}/"' in page

    response = client.post(f"/me/called/{listing.public_id}/", {"answer": "free"})
    client.post(f"/me/called/{listing.public_id}/", {"answer": "rented"})  # ignored: answered

    assert response["Location"].startswith("/me/called/?thanks=1")
    assert list(CallOutcome.objects.values_list("answer", flat=True)) == ["free"]
    listing.refresh_from_db()
    assert listing.last_confirmed_source == "seeker_outcome"
    after = text(client.get("/me/called/?thanks=1"))
    assert "You said: It was free" in after
    assert "You called about a home" not in text(client.get("/find/"))


def test_two_seekers_saying_rented_pause_the_home():
    listing = make_listing_in(PublicationState.PUBLISHED)
    for n in (1, 2):
        user, client = seeker(n)
        saw_number(user, listing)
        client.post(f"/me/called/{listing.public_id}/", {"answer": "rented"})

    listing.refresh_from_db()
    assert listing.publication_state == PublicationState.PAUSED
    assert listing.state_reason == StateReason.RENTED_OUTCOMES


def test_only_a_home_whose_number_the_seeker_saw_can_be_answered():
    listing = make_listing_in(PublicationState.PUBLISHED)
    _user, client = seeker()

    client.post(f"/me/called/{listing.public_id}/", {"answer": "free"})

    assert not CallOutcome.objects.exists()


def test_signed_out_the_page_sends_to_my_account():
    assert Client().get("/me/called/")["Location"] == "/me/"


def test_answering_needs_the_forms_safety_token():
    listing = make_listing_in(PublicationState.PUBLISHED)
    user = User.objects.create_user(username="caller-x", phone="9876500099")
    saw_number(user, listing)
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)

    response = client.post(f"/me/called/{listing.public_id}/", {"answer": "free"})

    assert response.status_code == 403
    assert not CallOutcome.objects.exists()
