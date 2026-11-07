"""The freshness timers as a background job (apps/listings/tasks.py, task P3-I08). The rules
themselves are tested in test_lifecycle.py; here: the job picks the right homes, changes them
through the lifecycle, and running it again changes nothing."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.listings.models import AvailabilityState, PublicationState, StateReason
from apps.listings.tasks import freshness_timers, run_freshness_timers
from apps.listings.tests.factories import make_listing_in

pytestmark = pytest.mark.django_db


def shown(days_since_answer: float, **fields):
    confirmed = timezone.now() - timedelta(days=days_since_answer)
    return make_listing_in(
        PublicationState.PUBLISHED, media=False, last_confirmed_at=confirmed, **fields
    )


def state(listing) -> tuple[str, str, str]:
    listing.refresh_from_db()
    return listing.publication_state, listing.availability_state, listing.state_reason


def test_a_fresh_home_is_left_alone():
    home = shown(1)

    assert run_freshness_timers() == {}
    assert state(home) == ("published", "available_now", "")


def test_after_7_days_it_needs_a_fresh_answer():
    home = shown(8)

    assert run_freshness_timers() == {"verification_required": 1}
    assert state(home) == ("published", "verification_required", "")


def test_after_21_days_it_stops_being_shown():
    home = shown(22)

    counts = run_freshness_timers()

    assert counts == {"verification_required": 1, "expired": 1}
    assert state(home) == ("expired", "verification_required", "no_confirmation")


def test_a_passed_move_in_date_needs_a_fresh_answer():
    passed = timezone.localdate() - timedelta(days=1)
    home = shown(3, availability_state=AvailabilityState.AVAILABLE_FROM, available_from=passed)

    assert run_freshness_timers() == {"verification_required": 1}
    assert state(home)[1] == "verification_required"


def test_a_move_in_date_still_ahead_is_not_due():
    ahead = timezone.localdate() + timedelta(days=10)
    home = shown(1, availability_state=AvailabilityState.AVAILABLE_FROM, available_from=ahead)

    assert run_freshness_timers() == {"not_due": 1}
    assert state(home)[1] == "available_from"


def test_our_teams_hold_never_expires():
    held = make_listing_in(
        PublicationState.PAUSED,
        media=False,
        state_reason=StateReason.OPS_HOLD,
        last_confirmed_at=timezone.now() - timedelta(days=30),
    )

    assert run_freshness_timers() == {"held": 1}
    assert state(held)[0] == "paused"


def test_an_owners_own_pause_expires_after_21_days():
    paused = make_listing_in(
        PublicationState.PAUSED,
        media=False,
        state_reason=StateReason.OWNER_REQUEST,
        availability_state=AvailabilityState.TEMPORARILY_UNAVAILABLE,
        last_confirmed_at=timezone.now() - timedelta(days=30),
    )

    assert run_freshness_timers() == {"expired": 1}
    assert state(paused)[0] == "expired"


def test_running_it_again_changes_nothing():
    shown(8)
    shown(22)
    run_freshness_timers()

    assert run_freshness_timers() == {}


def test_the_job_runs_the_timers():
    home = shown(8)

    assert freshness_timers(timestamp=0) == {"verification_required": 1}
    assert state(home)[1] == "verification_required"
