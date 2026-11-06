"""ListingMedia: database rules (each must refuse a bad row), storage keys, what is public."""

import pytest
from django.db import IntegrityError, transaction

from apps.listings.tests.factories import make_lister, make_listing
from apps.media.models import ListingMedia, MediaKind, MediaStatus, Room
from apps.media.tests.factories import allow_media, make_media
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = pytest.mark.django_db


@pytest.fixture
def listing():
    return make_listing()


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": MediaKind.BOARD_PHOTO, "room": Room.HALL},  # the board has no room
        {"kind": MediaKind.PHOTO, "room": ""},  # a photo needs one
        {"room_number": 0},
        {"room_number": 10},
        {"size_bytes": 0},
        {"status": MediaStatus.READY, "sha256": ""},
        {"status": MediaStatus.READY, "phash": None},
        {"status": MediaStatus.READY, "width": None},
        {"status": MediaStatus.READY, "kind": MediaKind.CLIP, "duration_seconds": None},
        {"status": MediaStatus.FAILED, "failure_code": ""},
        {"kind": MediaKind.VOICE_NOTE, "room": Room.HALL},  # a voice note has no room
        {"status": MediaStatus.READY, "kind": MediaKind.VOICE_NOTE, "duration_seconds": None},
        {"status": MediaStatus.READY, "kind": MediaKind.VOICE_NOTE, "sha256": ""},
        {"status": MediaStatus.READY, "kind": MediaKind.VOICE_NOTE, "processed_at": None},
        {"status": MediaStatus.READY, "kind": MediaKind.BOARD_PHOTO, "phash": None},
    ],
    ids=[
        "board-with-room",
        "photo-without-room",
        "room-number-0",
        "room-number-10",
        "empty-file",
        "ready-without-sha256",
        "ready-without-phash",
        "ready-without-size",
        "ready-clip-without-duration",
        "failed-without-reason",
        "voice-note-with-room",
        "ready-voice-note-without-length",
        "ready-voice-note-without-sha256",
        "ready-voice-note-without-processing-time",
        "ready-board-without-phash",
    ],
)
def test_the_database_refuses_inconsistent_rows(listing, fields):
    with pytest.raises(IntegrityError), transaction.atomic():
        make_media(listing, **fields)


def test_a_ready_voice_note_needs_no_picture(listing):
    note = make_media(listing, kind=MediaKind.VOICE_NOTE)

    assert (note.room, note.phash, note.width, note.duration_seconds) == ("", None, None, 20.0)
    assert note.quality_flags == []


def test_voice_notes_are_never_public(listing, django_user_model):
    owner = django_user_model.objects.create_user(username="owner-3")
    listing.lister.user = owner
    listing.lister.save(update_fields=["user"])
    allow_media(listing)  # even with the owner's media consent
    photo = make_media(listing)
    make_media(listing, kind=MediaKind.VOICE_NOTE)
    make_media(listing, kind=MediaKind.VOICE_NOTE, uploaded_by=owner)  # even "by the owner"

    assert list(ListingMedia.objects.public()) == [photo]


def test_a_voice_note_is_stored_privately(listing):
    note = make_media(listing, kind=MediaKind.VOICE_NOTE)

    assert note.storage_keys() == [
        f"private/originals/{note.public_id}",
        f"private/derived/{note.public_id}/voice.m4a",
    ]
    assert note.max_bytes == 5 * 1024 * 1024


def test_storage_keys_keep_board_photos_private(listing):
    photo = make_media(listing)
    clip = make_media(listing, kind=MediaKind.CLIP)
    board = make_media(listing, kind=MediaKind.BOARD_PHOTO)

    assert photo.original_key == f"private/originals/{photo.public_id}"
    assert photo.variant_key("thumb.webp") == f"public/media/{photo.public_id}/thumb.webp"
    assert clip.storage_keys()[-1] == f"public/media/{clip.public_id}/clip.mp4"
    assert all(key.startswith("private/") for key in board.storage_keys())


def test_public_lists_ready_photos_and_clips_in_order(listing):
    allow_media(listing)
    second = make_media(listing, position=2)
    first = make_media(listing, kind=MediaKind.CLIP, position=1)
    make_media(listing, kind=MediaKind.BOARD_PHOTO, position=0)
    make_media(listing, status=MediaStatus.UPLOADED, position=0)

    assert list(ListingMedia.objects.public()) == [first, second]


def test_capture_point_and_quality_flags(listing):
    media = make_media(listing, capture_gps="12.911600,77.638700", blur_score=20.0)

    assert media.capture_point == (12.9116, 77.6387)
    assert media.quality_flags == ["blurry"]
    assert make_media(listing).capture_point is None


def test_public_needs_the_owners_media_consent_for_our_teams_photos(listing):
    photo = make_media(listing)
    assert list(ListingMedia.objects.public()) == []  # taken by our team, no consent yet

    consent = allow_media(listing)
    assert list(ListingMedia.objects.public()) == [photo]

    consent.withdraw()  # withdrawn: hidden at once, with nothing to sync
    assert list(ListingMedia.objects.public()) == []


def test_a_consent_for_another_listing_or_lister_does_not_count(listing):
    other = make_listing()
    allow_media(other)
    make_media(listing)
    ConsentRecord.objects.create(
        lister=make_lister(),
        listing=listing,
        purpose=ConsentPurpose.MEDIA_CAPTURE,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="test-v1",
    )

    assert list(ListingMedia.objects.public()) == []


def test_the_owners_own_uploads_are_public_without_a_separate_consent(listing, django_user_model):
    owner = django_user_model.objects.create_user(username="owner-2")
    listing.lister.user = owner
    listing.lister.save(update_fields=["user"])

    photo = make_media(listing, uploaded_by=owner)

    assert list(ListingMedia.objects.public()) == [photo]
