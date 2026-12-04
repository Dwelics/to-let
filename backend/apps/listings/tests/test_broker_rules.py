"""A broker's home is sent and shown only with its fee known (D-47, task P4-I13).

0 = "no fee" is a known fee. The rule lives in lifecycle.missing_for_submit, so `submit` and
`approve` (the reviewer's "Show to seekers") both refuse; `for_seekers()` hides a shown home
whose fee became unknown.
"""

from __future__ import annotations

import pytest

from apps.listings import lifecycle
from apps.listings.lifecycle import TransitionError
from apps.listings.models import ListerRole, Listing, ListingType, PublicationState
from apps.listings.tests.factories import make_listing_in
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.ops.tests.factories import make_staff

pytestmark = pytest.mark.django_db

BROKER_FEE = {"code": "broker_fee"}


@pytest.fixture
def team():
    return make_staff(FIELD_TEAM)


@pytest.fixture
def reviewer():
    return make_staff(REVIEWER)


def draft(**fields) -> Listing:
    """A complete draft (photos, pin, the owner's answer): only the fields given differ."""
    return make_listing_in(PublicationState.DRAFT, **fields)


def refused(action, listing: Listing, by) -> TransitionError:
    with pytest.raises(TransitionError) as error:
        action(listing, by=by)
    assert error.value.code == "incomplete"
    return error.value


def state_of(listing: Listing) -> str:
    return Listing.objects.values_list("publication_state", flat=True).get(pk=listing.pk)


def test_a_brokers_home_without_its_fee_is_not_sent(team):
    listing = draft(lister_role=ListerRole.BROKER, brokerage_amount=None)

    error = refused(lifecycle.submit, listing, team)

    assert error.missing == [BROKER_FEE]
    assert "the broker's fee" in str(error)
    assert state_of(listing) == PublicationState.DRAFT


@pytest.mark.parametrize("fee", [0, 15000], ids=["no fee", "a fee"])
def test_a_known_fee_is_enough_and_none_is_a_known_fee(team, fee):
    listing = draft(lister_role=ListerRole.BROKER, brokerage_amount=fee)

    assert lifecycle.missing_for_submit(listing) == []
    lifecycle.submit(listing, by=team)
    assert state_of(listing) == PublicationState.SUBMITTED


@pytest.mark.parametrize("role", [ListerRole.OWNER, ListerRole.CARETAKER])
def test_owners_and_caretakers_have_no_fee_to_give(team, role):
    listing = draft(lister_role=role, brokerage_amount=None)

    assert lifecycle.missing_for_submit(listing) == []
    lifecycle.submit(listing, by=team)


def test_the_fee_is_named_with_the_money_before_the_answer_and_the_photos():
    listing = draft(
        lister_role=ListerRole.BROKER,
        listing_type=ListingType.LEASE,
        rent_amount=None,
        lease_amount=None,
        media=False,
    )
    Listing.objects.filter(pk=listing.pk).update(availability_state="unknown")
    listing.refresh_from_db()

    codes = [item["code"] for item in lifecycle.missing_for_submit(listing)]

    assert codes[:3] == ["lease_amount", "broker_fee", "availability"]


def test_a_home_that_became_a_brokers_in_review_is_not_shown_without_the_fee(team, reviewer):
    listing = draft()
    lifecycle.submit(listing, by=team)
    lifecycle.start_review(listing, by=reviewer)
    # Test set-up: the role changed after it was sent (the back office can change it).
    Listing.objects.filter(pk=listing.pk).update(lister_role=ListerRole.BROKER)
    listing.refresh_from_db()

    error = refused(lifecycle.approve, listing, reviewer)

    assert error.missing == [BROKER_FEE]
    assert state_of(listing) == PublicationState.IN_REVIEW


def test_with_the_fee_the_reviewer_can_show_it(team, reviewer):
    listing = draft(lister_role=ListerRole.BROKER, brokerage_amount=0)
    lifecycle.submit(listing, by=team)
    lifecycle.start_review(listing, by=reviewer)

    lifecycle.approve(listing, by=reviewer)

    assert state_of(listing) == PublicationState.PUBLISHED
    assert Listing.objects.for_seekers().filter(pk=listing.pk).exists()


def test_a_shown_brokers_home_whose_fee_became_unknown_leaves_search():
    listing = make_listing_in(
        PublicationState.PUBLISHED, lister_role=ListerRole.BROKER, brokerage_amount=0
    )
    assert Listing.objects.for_seekers().filter(pk=listing.pk).exists()

    Listing.objects.filter(pk=listing.pk).update(brokerage_amount=None)

    assert not Listing.objects.for_seekers().filter(pk=listing.pk).exists()
