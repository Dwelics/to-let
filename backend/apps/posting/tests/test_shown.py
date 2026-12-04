"""What reviewers and seekers see of a posted home (ADR-0011): who posted it, why the automatic
checks sent it to a person, and the website's bottom bar. TEST DATA ONLY."""

from __future__ import annotations

import pytest
from django.test import Client

from apps.listings.models import Listing, PublicationState, Source
from apps.listings.tests.factories import HSR_POINT, make_home, make_listing_in
from apps.ops.roles import REVIEWER
from apps.ops.tests.factories import make_staff
from apps.outbox import messages
from apps.posting import service
from apps.posting.models import Contributor, Relation, Standing
from apps.posting.tests.helpers import owner_post, person, sent_shared
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord
from apps.review.tests.helpers import client_for

pytestmark = pytest.mark.django_db


def text(response) -> str:
    return response.content.decode()


def checked_poster():
    poster = person()
    Contributor.objects.create(
        user=poster, phone_hash=poster.phone_hash, strikes=2, standing=Standing.CHECKED
    )
    return poster


# --- The reviewer ------------------------------------------------------------------------------


def test_the_reviewer_sees_who_posted_it_and_why_it_waits(area):
    post = sent_shared(user=checked_poster())
    service.answer_from_button(post, messages.SHOW_IT)
    api = client_for(make_staff(REVIEWER))

    rows = api.get("/api/v1/review/queue").json()["homes"]
    home = api.get(f"/api/v1/review/homes/{post.listing.public_id}").json()

    assert [(row["id"], row["posted"], row["added_by"]) for row in rows] == [
        (post.listing.public_id, Relation.TENANT, "")  # never the poster's account name
    ]
    assert home["posted"] == Relation.TENANT
    assert home["added_by"] == ""
    assert {"code": "posted", "problem": "poster_checked"} in home["warnings"]


# --- The seeker ----------------------------------------------------------------------------------


def test_a_shared_home_says_the_owner_said_yes(area):
    post = sent_shared(Relation.NEIGHBOUR)
    service.answer_from_button(post, messages.SHOW_IT)

    body = text(Client().get(f"/homes/{post.listing.public_id}/"))

    assert "Shared by a neighbour · the owner said yes" in body
    assert "Photos by our team" not in body


def test_an_owners_home_says_the_owner_posted_it(area):
    post = owner_post()
    service.send(post)

    body = text(Client().get(f"/homes/{post.listing.public_id}/"))

    assert "data-posted" in body
    assert "Posted by the owner" in body


def test_a_home_our_team_found_says_so(area):
    home = make_home(locality=area, location=HSR_POINT)
    listing = make_listing_in(PublicationState.PUBLISHED, home=home, source=Source.TO_LET_BOARD)
    ConsentRecord.objects.create(
        lister=listing.lister,
        listing=listing,
        purpose=ConsentPurpose.CONTACT_CALL,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="test-v1",
    )

    assert "Found by our team" in text(Client().get(f"/homes/{listing.public_id}/"))


# --- The bottom bar ----------------------------------------------------------------------------


MAIN_PAGES = {"/": "watch", "/find/": "search", "/post/": "post", "/saved/": "saved", "/me/": "me"}


@pytest.mark.parametrize(("address", "current"), MAIN_PAGES.items())
def test_each_main_page_has_the_bottom_bar_with_its_own_tab(area, address, current):
    body = text(Client().get(address))

    assert body.count("data-tabs") == 1
    assert f'aria-current="page" data-tab="{current}"' in body
    assert body.count('aria-current="page" data-tab=') == 1


def test_a_homes_own_page_has_no_bottom_bar(area):
    post = owner_post()
    service.send(post)
    listing = Listing.objects.get(pk=post.listing_id)

    assert "data-tabs" not in text(Client().get(f"/homes/{listing.public_id}/"))
