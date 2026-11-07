"""Media API over HTTP (docs/data-model-v1.md §6): the owner's app and our team's pages."""

import urllib.request

import pytest
from django.urls import reverse

from apps.accounts import tokens
from apps.media import pipeline
from apps.media.models import ListingMedia, MediaKind, MediaStatus
from apps.media.tests import samples
from apps.media.tests.factories import make_media
from apps.media.tests.test_pipeline import put
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.ops.tests.factories import make_staff

pytestmark = [pytest.mark.django_db, pytest.mark.integration]

# Never in these answers: fingerprints, scores, who uploaded, the camera's GPS point.
PRIVATE_KEYS = {"sha256", "phash", "blur_score", "brightness", "capture_gps", "uploaded_by"}


def listing_media_url(listing) -> str:
    return reverse("media:listing-media", args=[listing.public_id])


def finish_url(media_id: str) -> str:
    return reverse("media:media-finish", args=[media_id])


def item_url(media_id: str) -> str:
    return reverse("media:media-item", args=[media_id])


def start_body(data: bytes, **overrides) -> dict:
    body = {"kind": "photo", "room": "hall", "content_type": "image/jpeg", "size_bytes": len(data)}
    body.update(overrides)
    return body


@pytest.fixture
def owner_app(api, owner):
    """The owner's phone app: logged in with a real bearer token (ADR-0003)."""
    _session, issued = tokens.start_session(owner)
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {issued.access_token}")
    return api


def test_the_owner_app_uploads_lists_and_removes_a_photo(owner_app, listing, media_bucket):
    data = samples.jpeg_bytes()

    started = owner_app.post(listing_media_url(listing), start_body(data))
    assert started.status_code == 201, started.json()
    upload = started.json()["upload"]
    assert (upload["method"], upload["headers"]) == ("PUT", {"Content-Type": "image/jpeg"})
    media_id = started.json()["media"]["id"]

    assert put(upload["url"], data, "image/jpeg") == 200
    finished = owner_app.post(finish_url(media_id))
    assert finished.status_code == 200
    item = finished.json()["media"]
    assert (item["status"], item["failure"], item["width"], item["height"]) == (
        "ready",
        None,
        1200,
        900,
    )
    with urllib.request.urlopen(item["urls"]["thumb"], timeout=5) as response:
        assert response.headers["Content-Type"] == "image/webp"

    listed = owner_app.get(listing_media_url(listing)).json()["media"]
    assert [entry["id"] for entry in listed] == [media_id]

    assert owner_app.delete(item_url(media_id)).status_code == 204
    assert owner_app.get(listing_media_url(listing)).json() == {"media": []}


def test_answers_never_show_private_fields(owner_app, listing, media_bucket):
    data = samples.jpeg_bytes()
    started = owner_app.post(listing_media_url(listing), start_body(data)).json()
    put(started["upload"]["url"], data, "image/jpeg")

    response = owner_app.post(finish_url(started["media"]["id"]))

    item = response.json()["media"]
    assert not PRIVATE_KEYS & set(item)
    assert "12.91" not in response.content.decode()  # the GPS point
    assert item["quality_flags"] == []


def test_our_team_uploads_the_board_photo_from_a_staff_login(api, staff, listing, media_bucket):
    api.force_login(staff)  # staff pages use the session cookie
    data = samples.jpeg_bytes()

    started = api.post(listing_media_url(listing), start_body(data, kind="board_photo", room=""))

    assert started.status_code == 201, started.json()
    assert started.json()["media"]["kind"] == "board_photo"


def test_a_clip_waits_for_processing(owner_app, listing, media_bucket, tmp_path):
    data = samples.make_clip(tmp_path / "room.mp4", seconds=1).read_bytes()
    started = owner_app.post(
        listing_media_url(listing),
        start_body(data, kind="clip", room="bedroom", content_type="video/mp4"),
    ).json()
    put(started["upload"]["url"], data, "video/mp4")

    item = owner_app.post(finish_url(started["media"]["id"])).json()["media"]

    assert (item["status"], item["urls"]) == ("uploaded", {})


def test_seekers_and_strangers_are_refused(api, user, listing):
    api.force_authenticate(user())

    response = api.post(listing_media_url(listing), start_body(b"x" * 10))

    assert response.status_code == 403
    assert response.json()["error"] == "not_allowed"
    assert api.get(listing_media_url(listing)).status_code == 403


def test_a_login_is_needed(api, listing):
    assert api.get(listing_media_url(listing)).status_code in {401, 403}


def test_unknown_ids_are_404(owner_app, listing):
    assert owner_app.get(reverse("media:listing-media", args=["nosuchid22"])).json() == {
        "detail": "No such listing.",
        "error": "not_found",
    }
    assert owner_app.post(finish_url("nosuchid22")).status_code == 404
    assert owner_app.delete(item_url("nosuchid22")).status_code == 404


def test_bad_requests_say_what_is_wrong(owner_app, listing):
    response = owner_app.post(listing_media_url(listing), start_body(b"x", kind="selfie"))

    assert response.status_code == 400
    assert "kind" in response.json()


@pytest.mark.parametrize(
    ("body", "status", "error"),
    [
        ({"content_type": "image/gif"}, 400, "unsupported_format"),
        ({"size_bytes": 999_999_999}, 400, "too_large"),
        ({"room": ""}, 400, "bad_room"),
    ],
)
def test_rule_errors_have_stable_codes(owner_app, listing, body, status, error):
    response = owner_app.post(listing_media_url(listing), start_body(b"x" * 10, **body))

    assert (response.status_code, response.json()["error"]) == (status, error)


def test_staff_without_the_owners_consent_get_409(api, staff, listing):
    listing.consents.get().withdraw()
    api.force_login(staff)

    response = api.post(listing_media_url(listing), start_body(b"x" * 10))

    assert (response.status_code, response.json()["error"]) == (409, "media_consent_missing")


def test_finishing_too_early_is_409(owner_app, listing, media_bucket):
    started = owner_app.post(listing_media_url(listing), start_body(b"x" * 10)).json()

    response = owner_app.post(finish_url(started["media"]["id"]))

    assert (response.status_code, response.json()["error"]) == (409, "upload_missing")


def test_upload_starts_are_rate_limited(owner_app, listing, settings):
    rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {**rates, "media_upload": "2/hour"},
    }

    codes = [
        owner_app.post(listing_media_url(listing), start_body(b"x" * 10)).status_code
        for _ in range(3)
    ]

    assert codes == [201, 201, 429]
    assert owner_app.get(listing_media_url(listing)).status_code == 200  # reading is not limited


def test_our_team_records_a_voice_note_and_hears_it(api, staff, listing, media_bucket, tmp_path):
    api.force_login(staff)
    data = samples.make_recording(tmp_path / "note.webm").read_bytes()
    body = start_body(data, kind="voice_note", room="", content_type="audio/webm")

    started = api.post(listing_media_url(listing), body)
    assert started.status_code == 201, started.json()
    put(started.json()["upload"]["url"], data, "audio/webm")
    item = api.post(finish_url(started.json()["media"]["id"])).json()["media"]

    assert (item["kind"], item["room"], item["status"]) == ("voice_note", None, "ready")
    assert item["duration_seconds"] == pytest.approx(3.0, abs=0.1)
    # The API gives no link to it: a voice note opens only through a logged opener.
    assert item["urls"] == {}
    note = ListingMedia.objects.get(public_id=item["id"])
    with urllib.request.urlopen(pipeline.view_urls(note)["voice"], timeout=5) as response:
        assert response.headers["Content-Type"] == "audio/mp4"
    listed = api.get(listing_media_url(listing)).json()["media"]
    assert [(entry["kind"], entry["urls"]) for entry in listed] == [("voice_note", {})]


def test_the_api_never_links_the_board_photo_or_a_voice_note(api, staff, listing):
    make_media(listing, kind=MediaKind.BOARD_PHOTO)
    make_media(listing, kind=MediaKind.VOICE_NOTE)
    api.force_login(staff)

    listed = api.get(listing_media_url(listing)).json()["media"]

    assert sorted((entry["kind"], entry["urls"]) for entry in listed) == [
        ("board_photo", {}),
        ("voice_note", {}),
    ]


def test_only_a_reviewer_adds_or_removes_a_spoken_note(api, listing):
    body = start_body(b"x" * 10, kind="review_note", room="", content_type="audio/webm")
    field_team = make_staff(FIELD_TEAM)
    spoken = make_media(listing, kind=MediaKind.REVIEW_NOTE)

    api.force_login(field_team)
    started = api.post(listing_media_url(listing), body)
    removed = api.delete(item_url(spoken.public_id))
    api.force_login(make_staff(REVIEWER))
    by_reviewer = api.post(listing_media_url(listing), body)

    assert (started.status_code, started.json()["error"]) == (403, "not_allowed")
    assert (removed.status_code, removed.json()["error"]) == (403, "not_allowed")
    assert by_reviewer.status_code == 201
    assert by_reviewer.json()["media"]["kind"] == "review_note"


def test_the_owners_app_never_sees_adds_or_removes_voice_notes(owner_app, listing):
    note = make_media(listing, kind=MediaKind.VOICE_NOTE)
    body = start_body(b"x" * 10, kind="voice_note", room="", content_type="audio/webm")

    assert owner_app.get(listing_media_url(listing)).json() == {"media": []}
    started = owner_app.post(listing_media_url(listing), body)
    assert (started.status_code, started.json()["error"]) == (403, "not_allowed")
    removed = owner_app.delete(item_url(note.public_id))
    assert (removed.status_code, removed.json()["error"]) == (403, "not_allowed")
    assert ListingMedia.objects.filter(pk=note.pk).exists()


def test_the_owner_cannot_remove_the_board_photo(owner_app, listing):
    board = make_media(listing, kind=MediaKind.BOARD_PHOTO)

    response = owner_app.delete(item_url(board.public_id))

    assert (response.status_code, response.json()["error"]) == (403, "not_allowed")
    assert ListingMedia.objects.filter(pk=board.pk, status=MediaStatus.READY).exists()
