"""lifecycle.submit / approve need the media (docs/lifecycle-v1.md §4; provisional until P2-D06)."""

import pytest

from apps.listings import lifecycle
from apps.listings.lifecycle import TransitionError
from apps.listings.models import PublicationState, Source
from apps.listings.tests.factories import make_listing_in
from apps.media import rules
from apps.media.completeness import missing_media, missing_media_items
from apps.media.models import FailureCode, MediaKind, MediaStatus
from apps.media.tests.factories import allow_media, make_media

pytestmark = pytest.mark.django_db


def submit_error(listing, staff) -> str:
    with pytest.raises(TransitionError) as error:
        lifecycle.submit(listing, by=staff)
    assert error.value.code == "incomplete"
    return str(error.value)


def test_a_board_listing_needs_the_board_photo_and_three_photos(staff):
    listing = make_listing_in(PublicationState.DRAFT, media=False)

    message = submit_error(listing, staff)

    assert "the To-Let board photo" in message
    assert "3 more photos of the home" in message


def test_missing_media_comes_as_item_codes_for_screens(staff):
    listing = make_listing_in(PublicationState.DRAFT, media=False)

    with pytest.raises(TransitionError) as error:
        lifecycle.submit(listing, by=staff)

    expected = [{"code": "board_photo"}, {"code": "photos", "count": rules.MIN_READY_PHOTOS}]
    assert missing_media_items(listing) == expected
    assert error.value.missing == expected


def test_the_message_counts_what_is_still_missing(staff):
    listing = make_listing_in(PublicationState.DRAFT, media=False)
    allow_media(listing)
    make_media(listing, kind=MediaKind.BOARD_PHOTO)
    make_media(listing)
    make_media(listing)

    assert missing_media(listing) == ["1 more photo of the home"]


def test_with_the_media_it_goes_to_review(staff):
    listing = make_listing_in(PublicationState.DRAFT, media=False)
    allow_media(listing)
    make_media(listing, kind=MediaKind.BOARD_PHOTO)
    for _ in range(rules.MIN_READY_PHOTOS):
        make_media(listing)

    lifecycle.submit(listing, by=staff)

    assert listing.publication_state == PublicationState.SUBMITTED


def test_an_owners_own_listing_needs_no_board_photo():
    listing = make_listing_in(PublicationState.DRAFT, media=False, source=Source.OWNER_SELF)
    allow_media(listing)
    for _ in range(rules.MIN_READY_PHOTOS):
        make_media(listing)

    assert missing_media(listing) == []


def test_only_ready_photos_count():
    listing = make_listing_in(PublicationState.DRAFT, media=False, source=Source.OWNER_SELF)
    make_media(listing, status=MediaStatus.UPLOADED)
    make_media(listing, status=MediaStatus.FAILED, failure_code=FailureCode.CORRUPT)
    make_media(listing, kind=MediaKind.CLIP)  # clips are welcome, but cards need photos

    assert missing_media(listing) == ["3 more photos of the home"]


def test_approve_checks_again_if_photos_were_removed_meanwhile(staff):
    listing = make_listing_in(PublicationState.IN_REVIEW)
    listing.media.filter(kind=MediaKind.PHOTO).delete()

    with pytest.raises(TransitionError) as error:
        lifecycle.approve(listing, by=staff)

    assert error.value.code == "incomplete"
    assert "photos of the home" in str(error.value)


def test_our_teams_photos_count_only_with_the_owners_media_consent(staff):
    listing = make_listing_in(PublicationState.DRAFT, media=False, source=Source.OWNER_SELF)
    for _ in range(rules.MIN_READY_PHOTOS):
        make_media(listing, uploaded_by=staff)

    assert missing_media(listing) == ["3 more photos of the home"]  # no consent yet
    consent = allow_media(listing)
    assert missing_media(listing) == []
    consent.withdraw()  # the owner changes their mind: the photos can't be shown any more
    assert missing_media(listing) == ["3 more photos of the home"]


def test_the_owners_own_photos_count_without_a_separate_consent(django_user_model):
    listing = make_listing_in(PublicationState.DRAFT, media=False, source=Source.OWNER_SELF)
    owner = django_user_model.objects.create_user(username="owner-1")
    listing.lister.user = owner
    listing.lister.save(update_fields=["user"])
    for _ in range(rules.MIN_READY_PHOTOS):
        make_media(listing, uploaded_by=owner)

    assert missing_media(listing) == []
