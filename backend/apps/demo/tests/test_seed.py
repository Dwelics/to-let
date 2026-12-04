"""The demo homes (ADR-0010 D-57): made through the real steps, shown only in demo mode."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.capture import service as capture_service
from apps.demo import seed
from apps.listings.models import Listing, PublicationState, Source
from apps.media.models import ListingMedia, MediaKind, MediaStatus
from apps.privacy.models import ConsentPurpose, ConsentRecord
from apps.review import service as review_service

pytestmark = [pytest.mark.django_db, pytest.mark.integration]


@pytest.fixture
def area(db):
    """HSR Layout and its sectors, from the shipped shapes (what every start loads)."""
    call_command("load_localities", verbosity=0)


def test_seeding_makes_shown_demo_homes_through_the_real_steps(settings, media_bucket, area):
    queued = []

    result = seed.seed(2, defer_clips=queued.append)

    assert len(result.made) == 2
    assert queued == [listing.pk for listing in result.made]
    # The demo field team's app lists them (it shows homes made with the phone's draft id).
    team_list = capture_service.my_drafts(result.made[0].created_by)
    assert {listing.pk for listing in team_list} == {listing.pk for listing in result.made}
    for n, listing in enumerate(result.made, start=1):
        listing.refresh_from_db()
        assert listing.source == Source.DEMO
        assert listing.publication_state == PublicationState.PUBLISHED
        assert listing.lister.display_name == f"Demo owner {n}"
        assert listing.lister.phone == seed.phone_of(n)
        photos = ListingMedia.objects.filter(listing=listing, kind=MediaKind.PHOTO)
        assert photos.count() >= 5
        assert set(photos.values_list("status", flat=True)) == {MediaStatus.READY}
        assert ListingMedia.objects.filter(listing=listing, kind=MediaKind.BOARD_PHOTO).exists()
        purposes = set(
            ConsentRecord.objects.filter(listing=listing).values_list("purpose", flat=True)
        )
        assert ConsentPurpose.MEDIA_CAPTURE in purposes
        assert ConsentPurpose.CONTACT_CALL in purposes
    settings.DEMO_MODE = False
    assert not Listing.objects.for_seekers().filter(source=Source.DEMO).exists()
    settings.DEMO_MODE = True
    assert Listing.objects.for_seekers().filter(source=Source.DEMO).count() == 2


def test_the_last_demo_homes_wait_for_the_reviewer(settings, media_bucket, area, monkeypatch):
    waiting = [spec for spec in seed.HOMES if spec.to_review]
    assert len(waiting) == 2
    assert all(spec.to_review for spec in seed.HOMES[-2:])  # --count N stays all shown
    assert any(spec.lister_role == "broker" and spec.broker_fee for spec in waiting)
    monkeypatch.setattr(seed, "HOMES", (waiting[0],))
    settings.DEMO_MODE = True

    listing = seed.seed(1).made[0]

    assert listing.publication_state == PublicationState.SUBMITTED
    assert listing.last_confirmed_at is not None
    assert not Listing.objects.for_seekers().filter(pk=listing.pk).exists()
    queue = review_service.queue_json()
    assert [home["id"] for home in queue["homes"]] == [listing.public_id]
    old = timezone.now() - timedelta(days=6)
    Listing.objects.filter(pk=listing.pk).update(last_confirmed_at=old)
    assert seed.keep_fresh() == 1  # kept fresh while it waits


def test_the_clip_job_draws_a_walkthrough_from_the_homes_own_pictures(
    settings, media_bucket, area, monkeypatch
):
    settings.DEMO_MODE = True
    listing = seed.seed(1).made[0]
    real = seed.make_clip
    monkeypatch.setattr(seed, "make_clip", lambda paths, out: real(paths[:2], out, seconds=1.0))

    clip = seed.add_clip(listing)

    assert clip is not None
    assert clip.kind == MediaKind.CLIP
    assert clip.status == MediaStatus.READY
    assert seed.add_clip(listing) is None  # once


def test_the_command_runs_only_in_demo_mode_and_once_with_if_empty(settings, media_bucket, area):
    settings.DEMO_MODE = False
    with pytest.raises(CommandError, match="Demo mode is off"):
        call_command("seed_demo", "--count", "1")

    settings.DEMO_MODE = True
    call_command("seed_demo", "--count", "1", "--if-empty")
    call_command("seed_demo", "--count", "1", "--if-empty")

    assert seed.demo_homes().count() == 1


def test_the_command_never_runs_in_production(settings):
    settings.DJANGO_ENV = "production"
    settings.DEMO_MODE = True

    with pytest.raises(CommandError, match="production"):
        call_command("seed_demo", "--count", "1")


def test_remove_takes_every_demo_home_down(settings, media_bucket, area):
    settings.DEMO_MODE = True
    seed.seed(2)

    call_command("seed_demo", "--remove")

    states = set(seed.demo_homes().values_list("publication_state", flat=True))
    assert states == {PublicationState.REMOVED}


def test_demo_homes_never_go_stale_in_a_running_demo(settings, media_bucket, area):
    settings.DEMO_MODE = True
    listing = seed.seed(1).made[0]
    old = timezone.now() - timedelta(days=6)
    Listing.objects.filter(pk=listing.pk).update(last_confirmed_at=old)

    assert seed.keep_fresh() == 1

    listing.refresh_from_db()
    assert listing.last_confirmed_at > timezone.now() - timedelta(days=2)
    assert seed.keep_fresh() == 0  # fresh enough: nothing to do
