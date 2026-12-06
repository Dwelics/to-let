"""The demo homes (ADR-0010 D-57): made through the real steps, shown only in demo mode."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.utils import timezone

from apps.capture import service as capture_service
from apps.core.models import AuditLog
from apps.demo import seed
from apps.listings.models import Listing, PublicationState, Source
from apps.media.models import ListingMedia, MediaKind, MediaStatus
from apps.outbox import messages
from apps.posting import service as posting_service
from apps.posting.models import Post, Relation
from apps.posting.tests.helpers import basics, person, sent_shared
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


def test_three_homes_are_posted_on_the_website_through_the_real_steps(settings, media_bucket, area):
    settings.DEMO_MODE = True
    queued = []

    owner, tenant, neighbour = seed.seed_posts(defer_clips=queued.append)

    assert queued == [owner.listing_id, tenant.listing_id, neighbour.listing_id]
    assert [post.relation for post in (owner, tenant, neighbour)] == [
        "owner",
        "tenant",
        "neighbour",
    ]
    shown = Listing.objects.for_seekers()
    assert set(shown.values_list("pk", flat=True)) == {owner.listing_id, tenant.listing_id}
    assert set(seed.demo_homes().values_list("pk", flat=True)) == set(queued)
    assert neighbour.waiting_for_owner
    assert neighbour.code
    assert tenant.owner_answer == "yes"
    # The owner's phone: the tenant's owner said yes (and was thanked); the neighbour's waits;
    # the owner who posted their own home hears it is live (poster_live, D-68).
    chats = Client().get("/demo/phone/").content.decode()
    assert chats.count('class="chat-row"') == 3
    chat = Client().get(f"/demo/phone/?home={neighbour.listing.public_id}").content.decode()
    assert f'value="YES {neighbour.code}"' in chat
    # A waiting demo post never times out in a running demo.
    Post.objects.filter(pk=neighbour.pk).update(asked_at=timezone.now() - timedelta(days=6))
    seed.keep_fresh()
    assert Post.objects.get(pk=neighbour.pk).asked_at > timezone.now() - timedelta(minutes=1)
    settings.DEMO_MODE = False
    assert not Listing.objects.for_seekers().exists()


def test_a_shared_homes_walkthrough_waits_for_the_owners_yes(
    settings, media_bucket, area, monkeypatch
):
    settings.DEMO_MODE = True
    _owner, tenant, neighbour = seed.seed_posts()
    real = seed.make_clip
    monkeypatch.setattr(seed, "make_clip", lambda paths, out: real(paths[:2], out, seconds=1.0))

    assert seed.add_clip(neighbour.listing) is None  # no yes yet: no video from us
    clip = seed.add_clip(tenant.listing)

    assert clip is not None
    assert clip.status == MediaStatus.READY


def test_redraw_clips_draws_each_demo_video_again_and_goes_on_where_it_stopped(
    settings, media_bucket, area, monkeypatch
):
    settings.DEMO_MODE = True
    listing = seed.seed(1).made[0]
    real = seed.make_clip
    monkeypatch.setattr(seed, "make_clip", lambda paths, out: real(paths[:2], out, seconds=1.0))
    old = seed.add_clip(listing)

    assert seed.redraw_clips() == 1
    new = ListingMedia.objects.get(listing=listing, kind=MediaKind.CLIP)
    assert new.pk != old.pk
    assert new.status == MediaStatus.READY
    assert AuditLog.objects.filter(action="media.remove").count() == 1  # audited, as by hand
    assert seed.redraw_clips(since=new.created_at) == 0  # drawn already: left alone
    assert ListingMedia.objects.get(listing=listing, kind=MediaKind.CLIP).pk == new.pk


def test_visitors_homes_come_down_after_the_tour_and_seeded_homes_stay(
    settings, media_bucket, area
):
    settings.DEMO_MODE = True
    demo_home = seed.seed(1).made[0]
    posts = [sent_shared(Relation.NEIGHBOUR) for _ in range(2)]
    for post in posts:
        posting_service.answer_from_button(post, messages.SHOW_IT)  # the owner's yes: shown
    visitor, fresh = (post.listing for post in posts)
    draft = posting_service.start(person(), basics(Relation.NEIGHBOUR)).listing  # never sent
    long_ago = timezone.now() - seed.VISITOR_HOMES_STAY - timedelta(minutes=1)
    Listing.objects.filter(pk__in=[visitor.pk, demo_home.pk, draft.pk]).update(created_at=long_ago)

    assert seed.tidy_visitor_homes() == 1
    draft.refresh_from_db()
    assert draft.publication_state == PublicationState.DRAFT  # never shown: left alone
    visitor.refresh_from_db()
    fresh.refresh_from_db()
    demo_home.refresh_from_db()
    assert visitor.publication_state == PublicationState.REMOVED
    assert fresh.publication_state != PublicationState.REMOVED  # posted just now: it stays
    assert demo_home.publication_state != PublicationState.REMOVED  # the demo's own homes stay
    call_command("seed_demo", "--tidy")  # before a demo: every visitor's home, now
    fresh.refresh_from_db()
    assert fresh.publication_state == PublicationState.REMOVED
