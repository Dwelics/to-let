"""Post a home's helpers in demo mode (ADR-0011 §4): a sample home filled in, a sample video and
To-Let board through the real pipeline, the board's number on the last step, and the sent
post becoming the tour's own home. Demo mode only. TEST DATA ONLY."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.test import Client, RequestFactory

from apps.demo import samples, tour
from apps.media.models import MediaKind, MediaStatus
from apps.media.tests import samples as clips
from apps.posting import service
from apps.posting.models import Relation
from apps.posting.tests.helpers import add_board, add_photos, basics, person, signed_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo_on(settings):
    settings.DEMO_MODE = True
    return settings


@pytest.fixture
def sample_clip(monkeypatch, tmp_path):
    """The sample walkthrough without drawing it (that takes minutes): a real 10 s clip."""
    data = clips.make_clip(tmp_path / "walk.mp4", seconds=10).read_bytes()
    monkeypatch.setattr(samples, "walkthrough", lambda: data)
    return data


def text(response) -> str:
    return response.content.decode()


def neighbours_draft():
    """A neighbour started a post: no video, no board yet."""
    return service.start(person(), basics(Relation.NEIGHBOUR))


def tour_state(client: Client) -> dict:
    request = RequestFactory().get("/")
    request.COOKIES[tour.COOKIE] = client.cookies[tour.COOKIE].value
    return tour.read(request)


# --- The basics: a sample home --------------------------------------------------------------------


def test_the_basics_page_fills_in_a_sample_home_in_demo_mode(area, demo_on):
    client = signed_in(person())

    plain = text(client.get("/post/new/?as=neighbour"))
    filled = text(client.get("/post/new/?as=neighbour&sample=1"))

    assert 'href="/post/new/?as=neighbour&amp;sample=1" data-demo-fill>' in plain
    assert "data-demo-fill>" not in filled
    assert "data-demo-filled" in filled
    # The first area here, in the place box (D-68): its slug kept, its name shown.
    assert 'name="area" value="hsr-sector-2" data-where-area' in filled
    for picked in (
        'value="apartment" checked',
        'value="2bhk" checked',
        'value="rent" checked',
        'value="semi" checked',
        'value="family" checked',
        'value="26000"',
        'value="100000"',
    ):
        assert picked in filled, picked


def test_outside_demo_mode_there_is_no_sample_home(area):
    page = text(signed_in(person()).get("/post/new/?as=neighbour&sample=1"))

    assert "data-demo-fill" not in page
    assert 'value="26000"' not in page


# --- The video page: a sample video and board ----------------------------------------------------


def test_a_sample_video_and_board_go_through_the_pipeline(area, demo_on, media_bucket, sample_clip):
    post = neighbours_draft()
    client = signed_in(post.poster)
    url = f"/post/{post.listing.public_id}/sample/"

    page = text(client.get(f"/post/{post.listing.public_id}/video/"))
    for kind in ("clip", "board_photo", "clip"):  # the second clip: a double tap adds nothing
        response = client.post(url, {"kind": kind})
        assert response.status_code == 303
        assert response["Location"] == f"/post/{post.listing.public_id}/video/"
    after = text(client.get(f"/post/{post.listing.public_id}/video/"))

    assert "data-demo-video" in page
    assert "data-demo-board" in page
    media = {m.kind: m for m in post.listing.media.all()}
    assert sorted(media) == [MediaKind.BOARD_PHOTO, MediaKind.CLIP]
    assert post.listing.media.count() == 2
    assert media[MediaKind.CLIP].status == MediaStatus.READY  # processed at once, for the tour
    assert media[MediaKind.BOARD_PHOTO].status == MediaStatus.READY
    assert {m.uploaded_by_id for m in media.values()} == {post.poster_id}
    assert "data-demo-video" not in after
    assert "data-demo-board" not in after


def test_samples_are_for_the_demo_and_the_poster_only(area, demo_on, media_bucket, sample_clip):
    post = neighbours_draft()
    owners = service.start(person(), basics(Relation.OWNER))
    url = f"/post/{post.listing.public_id}/sample/"

    assert signed_in(person()).post(url, {"kind": "clip"}).status_code == 404  # not theirs
    assert Client().post(url, {"kind": "clip"}).status_code == 404  # nobody signed in
    assert signed_in(post.poster).post(url, {"kind": "voice_note"}).status_code == 404
    board_of_owner = f"/post/{owners.listing.public_id}/sample/"
    assert signed_in(owners.poster).post(board_of_owner, {"kind": "board_photo"}).status_code == 404
    demo_on.DEMO_MODE = False
    assert signed_in(post.poster).post(url, {"kind": "clip"}).status_code == 404
    assert not post.listing.media.exists()


def test_the_video_page_offers_no_samples_outside_demo_mode(area):
    post = neighbours_draft()

    page = text(signed_in(post.poster).get(f"/post/{post.listing.public_id}/video/"))

    assert "data-demo-media" not in page


# --- The last step: the board's number, and the tour's own home ----------------------------------


def test_the_boards_number_is_filled_in_and_send_makes_it_the_tours_home(area, demo_on):
    post = neighbours_draft()
    add_photos(post)
    add_board(post)
    client = signed_in(post.poster)
    number = tour.owner_number(post)

    page = text(client.get(f"/post/{post.listing.public_id}/finish/"))
    sent = client.post(f"/post/{post.listing.public_id}/finish/", {"owner_phone": number})

    assert f'value="{number}"' in page
    assert "data-demo-number" in page
    assert sent.status_code == 303
    assert tour_state(client)["post"] == post.listing.public_id
    post.refresh_from_db()
    assert post.sent_at is not None
    assert post.listing.lister.phone == f"+91{number}"


def test_outside_demo_mode_the_owners_number_is_left_empty(area):
    post = neighbours_draft()
    add_photos(post)
    add_board(post)

    page = text(signed_in(post.poster).get(f"/post/{post.listing.public_id}/finish/"))

    assert "data-demo-number" not in page
    assert f'value="{tour.owner_number(post)}"' not in page


def test_the_tours_numbers_are_ten_digit_mobiles_apart_from_the_demos_others():
    numbers = {tour.owner_number(SimpleNamespace(pk=pk)) for pk in (1, 42, 12_345, 99_999)}

    assert all(len(n) == 10 and n.startswith("80009") for n in numbers)
    assert len(numbers) == 4  # one per post (up to 100,000 tour homes)
