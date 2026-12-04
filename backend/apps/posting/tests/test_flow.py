"""One video is enough (ADR-0011 D-63): the owner records the home, the video goes to our
storage, the worker processes it, the timer cuts photos from it, checks the home and shows it.
Real storage and ffmpeg, so it runs inside docker compose. TEST DATA ONLY."""

from __future__ import annotations

import json

import pytest

from apps.listings.models import Listing, PublicationState
from apps.media import pipeline
from apps.media.models import MediaKind, MediaStatus
from apps.media.tests import samples
from apps.media.tests.test_pipeline import put
from apps.posting import frames, service
from apps.posting.models import Post
from apps.posting.tests.helpers import LAT, LNG, person, signed_in

pytestmark = [pytest.mark.django_db, pytest.mark.integration]


def test_one_video_is_enough_to_show_a_home(area, media_bucket, tmp_path):
    owner = person()
    client = signed_in(owner)
    made = client.post(
        "/post/new/?as=owner",
        {
            "home_type": "apartment",
            "bhk": "1bhk",
            "listing_type": "rent",
            "amount": "14000",
            "free": "now",
            "lat": str(LAT),
            "lng": str(LNG),
        },
    )
    assert made.status_code == 303
    public_id = Post.objects.get(poster=owner).listing.public_id
    video = samples.make_clip(tmp_path / "walk.mp4", seconds=10).read_bytes()

    started = client.post(
        f"/post/{public_id}/media/",
        json.dumps({"kind": "clip", "content_type": "video/mp4", "size": len(video)}),
        content_type="application/json",
    )
    assert started.status_code == 201, started.content
    ticket = started.json()
    assert put(ticket["url"], video, "video/mp4") == 200
    done = client.post(f"/post/{public_id}/media/{ticket['id']}/done/")
    assert done.json()["status"] == MediaStatus.UPLOADED  # the worker processes videos
    sent = client.post(f"/post/{public_id}/finish/", {"show_number": "yes", "weekly": "yes"})
    assert sent.status_code == 303
    listing = Listing.objects.get(public_id=public_id)
    assert listing.publication_state == PublicationState.DRAFT

    assert pipeline.process_pending()[MediaStatus.READY] == 1
    assert service.run_timers()["advanced"] == 1

    listing.refresh_from_db()
    assert listing.publication_state == PublicationState.PUBLISHED
    photos = listing.media.public().filter(kind=MediaKind.PHOTO)
    assert photos.count() == frames.FRAMES
    assert all(photo.uploaded_by == owner and photo.phash is not None for photo in photos)
    assert 'data-stage="shown"' in client.get(f"/post/{public_id}/").content.decode()
