"""Brokers' homes on the review screen (D-47, task P4-I13): the fee must be known before "Show to
seekers"; the screen gets the role and the fee; a number that is "the owner" of other homes too
comes as a warning with the count. The screen's own drawing: scripts/e2e_review.py."""

from __future__ import annotations

import pytest

from apps.listings.models import ListerRole, Listing, PublicationState
from apps.listings.tests.factories import make_home, make_listing_in
from apps.review.tests.helpers import home_url, sent_home

pytestmark = pytest.mark.django_db


def warnings(api, listing) -> list[dict]:
    return api.get(home_url(listing)).json()["warnings"]


def test_a_brokers_home_without_its_fee_says_so_and_is_not_shown(api, area, team):
    listing = sent_home(area, team, lister_role=ListerRole.BROKER, brokerage_amount=15000)
    # Test set-up: the fee was cleared after the home was sent (e.g. in the back office).
    Listing.objects.filter(pk=listing.pk).update(brokerage_amount=None)

    body = api.get(home_url(listing)).json()
    response = api.post(home_url(listing, "approve"))

    assert body["listing"]["lister_role"] == "broker"
    assert body["listing"]["brokerage_amount"] is None
    assert {"code": "incomplete", "missing": [{"code": "broker_fee"}]} in body["warnings"]
    assert response.status_code == 409
    assert response.json()["error"] == "incomplete"
    assert response.json()["missing"] == [{"code": "broker_fee"}]
    listing.refresh_from_db()
    assert listing.publication_state == PublicationState.IN_REVIEW


@pytest.mark.parametrize("fee", [0, 15000], ids=["no fee", "a fee"])
def test_with_the_fee_known_the_broker_and_the_fee_come_with_the_home(api, area, team, fee):
    listing = sent_home(area, team, lister_role=ListerRole.BROKER, brokerage_amount=fee)

    body = api.get(home_url(listing)).json()
    response = api.post(home_url(listing, "approve"))

    assert (body["listing"]["lister_role"], body["listing"]["brokerage_amount"]) == ("broker", fee)
    assert body["warnings"] == []
    assert response.status_code == 200
    assert response.json()["state"] == PublicationState.PUBLISHED


def test_a_number_that_is_the_owner_of_other_homes_too_is_named_with_the_count(api, area, team):
    listing = sent_home(area, team)
    for _ in range(2):
        make_listing_in(
            PublicationState.PUBLISHED, lister=listing.lister, home=make_home(locality=area)
        )

    found = warnings(api, listing)

    assert {"code": "same_number", "homes": 2} in found


def test_the_count_comes_right_after_what_is_missing(api, area, team):
    listing = sent_home(area, team, lister_role=ListerRole.BROKER, brokerage_amount=0)
    make_listing_in(PublicationState.DRAFT, lister=listing.lister, home=make_home(locality=area))
    Listing.objects.filter(pk=listing.pk).update(brokerage_amount=None)

    codes = [w["code"] for w in warnings(api, listing)]

    assert codes[:2] == ["incomplete", "same_number"]


def test_one_owner_with_one_home_gets_no_warning(api, sent):
    assert warnings(api, sent) == []
