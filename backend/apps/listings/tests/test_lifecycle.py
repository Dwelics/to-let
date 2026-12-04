"""Listing lifecycle (P3-I04; spec: docs/lifecycle-v1.md).

Acceptance: every legal transition works, every illegal one raises an error, and every change
leaves history. The 10 scenarios of the spec (§11) are in TestScenarios.
"""

import itertools
from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone

from apps.core.audit import history_for
from apps.listings import lifecycle
from apps.listings.lifecycle import RULES, SeekerOutcome, TransitionError
from apps.listings.models import (
    AvailabilityEvent,
    AvailabilityEventKind,
    AvailabilityState,
    ConfirmationSource,
    Listing,
    ListingType,
    PublicationState,
    StateReason,
)
from apps.listings.tests.factories import make_home, make_listing, make_listing_in
from apps.ops.roles import ROLES

pytestmark = pytest.mark.django_db

P, A, R, S = PublicationState, AvailabilityState, StateReason, ConfirmationSource
KIND = AvailabilityEventKind


@pytest.fixture
def user(django_user_model):
    """Make users on demand: user(), user(is_staff=True), ..."""
    numbers = itertools.count(1)

    def make(**fields):
        return django_user_model.objects.create_user(username=f"u-test-{next(numbers)}", **fields)

    return make


@pytest.fixture
def staff(user):
    """A staff member with every role (apps/ops/roles.py); apps/ops/tests check each role."""
    member = user(is_staff=True)
    member.groups.set(Group.objects.filter(name__in=ROLES))
    return member


def days_ago(days: float):
    return timezone.now() - timedelta(days=days)


def today_plus(days: int):
    return timezone.localdate() + timedelta(days=days)


def owned_by(listing: Listing, owner) -> Listing:
    listing.lister.user = owner
    listing.lister.save(update_fields=["user"])
    return listing


def set_fields(listing: Listing, **fields) -> Listing:
    """Change fields straight in the database (test set-up only)."""
    Listing.objects.filter(pk=listing.pk).update(**fields)
    listing.refresh_from_db()
    return listing


def refused(action, *args, code: str, **kwargs) -> TransitionError:
    with pytest.raises(TransitionError) as error:
        action(*args, **kwargs)
    assert error.value.code == code, str(error.value)
    return error.value


def events(listing: Listing, kind=None) -> list[AvailabilityEvent]:
    found = listing.availability_events.order_by("pk")
    return list(found.filter(kind=kind) if kind else found)


# --- The transition table (docs/lifecycle-v1.md §4) ---------------------------------------


def run(action: str, listing: Listing, staff, seeker):
    match action:
        case "submit":
            return lifecycle.submit(listing, by=staff)
        case "start_review":
            return lifecycle.start_review(listing, by=staff)
        case "request_correction":
            return lifecycle.request_correction(listing, by=staff, reason=R.MISSING_DETAILS)
        case "reject":
            return lifecycle.reject(listing, by=staff, reason=R.BAIT_OR_FAKE)
        case "approve":
            return lifecycle.approve(listing, by=staff)
        case "confirm_availability":
            return lifecycle.confirm_availability(
                listing, by=staff, source=S.OWNER_CALL, state=A.AVAILABLE_NOW
            )
        case "pause":
            return lifecycle.pause(listing, by=staff, reason=R.OPS_HOLD)
        case "resume":
            return lifecycle.resume(listing, by=staff)
        case "require_verification":
            return lifecycle.require_verification(listing)
        case "expire":
            return lifecycle.expire(listing)
        case "mark_rented":
            return lifecycle.mark_rented(listing, by=staff, source=S.OWNER_CALL)
        case "remove":
            return lifecycle.remove(listing, by=staff, reason=R.FRAUD)
        case "record_seeker_outcome":
            return lifecycle.record_seeker_outcome(
                listing, seeker=seeker, outcome=SeekerOutcome.AVAILABLE
            )
    raise AssertionError(f"unknown action {action}")


@pytest.mark.parametrize("state", list(P))
@pytest.mark.parametrize("action", list(RULES))
def test_the_transition_table(action, state, staff, user):
    fields = {}
    if action == "require_verification":
        fields["last_confirmed_at"] = days_ago(8)
    if action == "expire":
        fields["last_confirmed_at"] = days_ago(22)
        if state == P.PAUSED:
            fields["state_reason"] = R.OWNER_REQUEST
    listing = make_listing_in(state, **fields)

    if action == "expire" and state == P.EXPIRED:
        assert lifecycle.expire(listing) is False  # already expired: nothing to do
    elif state in RULES[action].from_states:
        run(action, listing, staff, user())
    else:
        refused(run, action, listing, staff, user(), code="wrong_state")
        assert Listing.objects.get(pk=listing.pk).publication_state == state


# --- Who may act ---------------------------------------------------------------------------


class TestWhoMayAct:
    def test_the_owner_may_submit_their_own_draft(self, user):
        owner = user()
        listing = owned_by(make_listing_in(P.DRAFT), owner)

        lifecycle.submit(listing, by=owner)

        assert listing.publication_state == P.SUBMITTED

    @pytest.mark.parametrize("who", ["stranger", "inactive staff"])
    def test_others_may_not_submit(self, who, user):
        by = {
            "stranger": user(),
            "inactive staff": user(is_staff=True, is_active=False),
        }[who]

        refused(lifecycle.submit, make_listing_in(P.DRAFT), by=by, code="not_allowed")

    def test_the_system_sends_shows_and_closes_a_posted_home(self):
        # ADR-0011 D-62, D-64: a home posted on the website, after the automatic checks.
        listing = make_listing_in(P.DRAFT)

        lifecycle.submit(listing, by=None)
        lifecycle.start_review(listing, by=None)
        lifecycle.approve(listing, by=None)

        assert listing.publication_state == P.PUBLISHED
        refused(lifecycle.reject, listing, by=None, reason=R.BAIT_OR_FAKE, code="not_allowed")

    def test_the_owner_may_not_approve(self, user):
        owner = user()
        listing = owned_by(make_listing_in(P.IN_REVIEW), owner)

        refused(lifecycle.approve, listing, by=owner, code="not_allowed")

    @pytest.mark.parametrize(
        ("who", "source", "allowed"),
        [
            ("owner", S.OWNER_APP, True),
            ("owner", S.OWNER_CALL, False),
            ("system", S.OWNER_WHATSAPP, True),
            ("system", S.OWNER_APP, False),
            ("staff", S.FIELD_VISIT, True),
            ("staff", S.SEEKER_OUTCOME, False),
        ],
    )
    def test_who_may_report_which_source(self, who, source, allowed, staff, user):
        owner = user()
        listing = owned_by(make_listing_in(P.PUBLISHED), owner)
        by = {"owner": owner, "system": None, "staff": staff}[who]
        confirm = {"by": by, "source": source, "state": A.AVAILABLE_NOW}

        if allowed:
            lifecycle.confirm_availability(listing, **confirm)
            assert listing.last_confirmed_source == source
        else:
            refused(lifecycle.confirm_availability, listing, **confirm, code="bad_source")
            # "Rented" follows the same source rules.
            refused(lifecycle.mark_rented, listing, by=by, source=source, code="bad_source")

    @pytest.mark.parametrize(
        ("who", "reason", "allowed"),
        [
            ("owner", R.OWNER_REQUEST, True),
            ("owner", R.OPS_HOLD, False),
            ("system", R.OWNER_REQUEST, True),
            ("system", R.RENTED_OUTCOMES, True),
            ("system", R.OPS_HOLD, False),
            ("staff", R.REPORT_MONEY_ASKED, True),
            ("staff", R.RENTED_OUTCOMES, False),
        ],
    )
    def test_who_may_pause_for_which_reason(self, who, reason, allowed, staff, user):
        owner = user()
        listing = owned_by(make_listing_in(P.PUBLISHED), owner)
        by = {"owner": owner, "system": None, "staff": staff}[who]

        if allowed:
            lifecycle.pause(listing, by=by, reason=reason)
            assert (listing.publication_state, listing.state_reason) == (P.PAUSED, reason)
        else:
            refused(lifecycle.pause, listing, by=by, reason=reason, code="bad_reason")

    def test_who_may_remove_for_which_reason(self, staff, user):
        owner = user()
        listing = owned_by(make_listing_in(P.PUBLISHED), owner)

        refused(lifecycle.remove, listing, by=owner, reason=R.FRAUD, code="bad_reason")
        # The system closes only for the owner's own answer about a shared home (ADR-0011).
        refused(lifecycle.remove, listing, by=None, reason=R.FRAUD, code="bad_reason")
        lifecycle.remove(listing, by=owner, reason=R.OWNER_WITHDREW)

        assert (listing.publication_state, listing.state_reason) == (P.REMOVED, R.OWNER_WITHDREW)

    @pytest.mark.parametrize("reason", [R.NOT_OWNER_CLAIM, R.NOT_AVAILABLE, R.LISTER_UNREACHABLE])
    def test_the_system_closes_a_shared_home_for_the_owners_answer(self, reason):
        listing = make_listing_in(P.DRAFT)

        lifecycle.remove(listing, by=None, reason=reason)

        assert (listing.publication_state, listing.state_reason) == (P.REMOVED, reason)

    def test_the_owner_may_mark_their_home_rented_in_the_app(self, user):
        owner = user()
        listing = owned_by(make_listing_in(P.PUBLISHED), owner)

        lifecycle.mark_rented(listing, by=owner, source=S.OWNER_APP)

        assert listing.publication_state == P.CLOSED_RENTED

    def test_review_reasons_must_fit_the_action(self, staff):
        listing = make_listing_in(P.IN_REVIEW)

        refused(lifecycle.request_correction, listing, by=staff, reason=R.FRAUD, code="bad_reason")
        refused(lifecycle.reject, listing, by=staff, reason=R.OWNER_REQUEST, code="bad_reason")


# --- Review guards ---------------------------------------------------------------------------


class TestReview:
    @pytest.mark.parametrize(
        ("fields", "missing"),
        [
            ({"lister": None}, "lister"),
            ({"rent_amount": None}, "rent amount"),
            (
                {"listing_type": ListingType.LEASE, "rent_amount": None, "lease_amount": None},
                "lease amount",
            ),
            ({"availability_state": A.UNKNOWN}, "availability"),
        ],
    )
    def test_submit_needs_a_complete_listing(self, fields, missing, staff):
        listing = make_listing_in(P.DRAFT, **fields)

        error = refused(lifecycle.submit, listing, by=staff, code="incomplete")

        assert missing in str(error)
        assert Listing.objects.get(pk=listing.pk).publication_state == P.DRAFT

    @pytest.mark.parametrize(
        ("fields", "code"),
        [
            ({"lister": None}, "lister"),
            ({"rent_amount": None}, "rent_amount"),
            (
                {"listing_type": ListingType.LEASE, "rent_amount": None, "lease_amount": None},
                "lease_amount",
            ),
            ({"availability_state": A.UNKNOWN}, "availability"),
        ],
    )
    def test_incomplete_names_each_missing_item_by_code(self, fields, code, staff):
        # Screens show these codes in English or Kannada (copy deck missing.*, P2-D12).
        listing = make_listing_in(P.DRAFT, **fields)

        error = refused(lifecycle.submit, listing, by=staff, code="incomplete")

        assert {"code": code} in error.missing
        assert error.missing == lifecycle.missing_for_submit(listing)

    def test_a_complete_listing_misses_nothing(self):
        assert lifecycle.missing_for_submit(make_listing_in(P.DRAFT)) == []

    def test_approve_needs_the_map_pin(self, staff):
        listing = make_listing_in(P.IN_REVIEW, home=make_home())

        refused(lifecycle.approve, listing, by=staff, code="no_location")

    def test_approve_needs_a_confirmation_from_the_last_7_days(self, staff):
        listing = make_listing_in(P.IN_REVIEW, last_confirmed_at=days_ago(7.1))

        refused(lifecycle.approve, listing, by=staff, code="confirmation_too_old")

    def test_approve_keeps_the_first_publish_date(self, staff):
        first_published = days_ago(50)
        listing = make_listing_in(P.IN_REVIEW, published_at=first_published)

        lifecycle.approve(listing, by=staff)

        assert listing.published_at == first_published


# --- Availability ----------------------------------------------------------------------------


class TestConfirmAvailability:
    @pytest.mark.parametrize(
        ("state", "date_field", "days_from_today", "code"),
        [
            (A.RENTED, None, None, "bad_state"),
            (A.AVAILABLE_FROM, None, None, "bad_date"),
            (A.AVAILABLE_FROM, "available_from", 0, "bad_date"),
            (A.OCCUPIED_UNTIL, "occupied_until", -1, "bad_date"),
        ],
    )
    def test_bad_confirmations_are_refused(self, state, date_field, days_from_today, code, staff):
        listing = make_listing_in(P.PUBLISHED)
        dates = {date_field: today_plus(days_from_today)} if date_field else {}

        refused(
            lifecycle.confirm_availability,
            listing,
            by=staff,
            source=S.OWNER_CALL,
            state=state,
            **dates,
            code=code,
        )

    def test_a_time_in_the_future_is_refused(self, staff):
        refused(
            lifecycle.confirm_availability,
            make_listing_in(P.PUBLISHED),
            by=staff,
            source=S.OWNER_CALL,
            state=A.AVAILABLE_NOW,
            occurred_at=timezone.now() + timedelta(hours=1),
            code="future",
        )

    def test_each_state_keeps_only_its_own_date(self, staff):
        listing = make_listing_in(P.PUBLISHED)
        confirm = {"by": staff, "source": S.OWNER_CALL}

        lifecycle.confirm_availability(
            listing, **confirm, state=A.AVAILABLE_FROM, available_from=today_plus(10)
        )
        assert (listing.available_from, listing.occupied_until) == (today_plus(10), None)

        lifecycle.confirm_availability(
            listing, **confirm, state=A.OCCUPIED_UNTIL, occupied_until=today_plus(0)
        )
        assert (listing.available_from, listing.occupied_until) == (None, today_plus(0))

    def test_an_older_report_is_kept_but_changes_nothing(self, staff):
        listing = make_listing_in(P.PUBLISHED)
        newest = listing.last_confirmed_at
        audit_rows = history_for(listing).count()

        lifecycle.confirm_availability(
            listing,
            by=staff,
            source=S.OWNER_CALL,
            state=A.AVAILABLE_FROM,
            available_from=today_plus(5),
            occurred_at=days_ago(1),
        )

        assert listing.availability_state == A.AVAILABLE_NOW
        assert listing.last_confirmed_at == newest
        assert events(listing, KIND.CONFIRMED)[0].available_from == today_plus(5)
        assert history_for(listing).count() == audit_rows

    def test_the_same_report_twice_changes_nothing_new(self, staff):
        # For example a WhatsApp webhook delivered twice. Both reports stay in the history;
        # P4-I06 removes duplicates by message id before they get here.
        listing = make_listing_in(P.PUBLISHED)
        report = {
            "by": staff,
            "source": S.OWNER_WHATSAPP,
            "state": A.AVAILABLE_NOW,
            "occurred_at": timezone.now(),
        }
        lifecycle.confirm_availability(listing, **report)
        audit_rows = history_for(listing).count()

        lifecycle.confirm_availability(listing, **report)

        assert history_for(listing).count() == audit_rows
        assert len(events(listing, KIND.CONFIRMED)) == 2

    def test_it_ends_an_owner_pause(self, staff):
        listing = make_listing_in(
            P.PAUSED, state_reason=R.OWNER_REQUEST, availability_state=A.TEMPORARILY_UNAVAILABLE
        )

        lifecycle.confirm_availability(
            listing, by=staff, source=S.OWNER_CALL, state=A.AVAILABLE_NOW
        )

        assert (listing.publication_state, listing.state_reason) == (P.PUBLISHED, "")

    def test_it_does_not_end_a_report_pause(self, staff):
        listing = make_listing_in(P.PAUSED, state_reason=R.REPORT_MONEY_ASKED)

        lifecycle.confirm_availability(
            listing, by=staff, source=S.OWNER_CALL, state=A.AVAILABLE_NOW
        )

        assert listing.publication_state == P.PAUSED

    def test_it_clears_verification_required(self, staff):
        listing = make_listing_in(P.PUBLISHED, availability_state=A.VERIFICATION_REQUIRED)

        lifecycle.confirm_availability(listing, by=staff, source=S.OPS_CALL, state=A.AVAILABLE_NOW)

        assert listing in Listing.objects.confirmed_available()


# --- Visibility ------------------------------------------------------------------------------


class TestPauseAndResume:
    @pytest.mark.parametrize(
        ("who", "source"),
        [("owner", S.OWNER_APP), ("system", S.OWNER_WHATSAPP), ("staff", S.OWNER_CALL)],
    )
    def test_an_owner_pause_says_temporarily_unavailable(self, who, source, staff, user):
        owner = user()
        listing = owned_by(make_listing_in(P.PUBLISHED), owner)
        by = {"owner": owner, "system": None, "staff": staff}[who]

        lifecycle.pause(listing, by=by, reason=R.OWNER_REQUEST)

        assert listing.availability_state == A.TEMPORARILY_UNAVAILABLE
        event = events(listing, KIND.TEMPORARILY_UNAVAILABLE)[0]
        assert (event.source, event.actor) == (source, by)

    def test_a_report_pause_keeps_the_availability(self):
        listing = make_listing_in(P.PUBLISHED)

        lifecycle.pause(listing, by=None, reason=R.REPORT_MONEY_ASKED)

        assert listing.availability_state == A.AVAILABLE_NOW
        assert events(listing) == []
        assert listing not in Listing.objects.confirmed_available()

    def test_staff_cannot_end_an_owner_pause(self, staff):
        listing = make_listing_in(P.PAUSED, state_reason=R.OWNER_REQUEST)

        refused(lifecycle.resume, listing, by=staff, code="owner_paused")

    def test_staff_end_an_ops_hold(self, staff):
        listing = make_listing_in(P.PAUSED, state_reason=R.OPS_HOLD)

        lifecycle.resume(listing, by=staff, note="Checked with the owner")

        assert (listing.publication_state, listing.state_reason) == (P.PUBLISHED, "")
        assert history_for(listing).last().note == "Checked with the owner"


class TestTimers:
    def test_verification_is_not_due_while_confirmed(self):
        refused(
            lifecycle.require_verification,
            make_listing_in(P.PUBLISHED, last_confirmed_at=days_ago(2)),
            code="not_due",
        )

    def test_an_old_confirmation_needs_verification_once(self):
        listing = make_listing_in(P.PUBLISHED, last_confirmed_at=days_ago(7))

        assert lifecycle.require_verification(listing) is True
        assert lifecycle.require_verification(listing) is False  # safe to run twice

        assert listing.availability_state == A.VERIFICATION_REQUIRED
        assert len(events(listing, KIND.UNCONFIRMED)) == 1
        assert history_for(listing).last().reason == "no_recent_confirmation"
        assert listing not in Listing.objects.confirmed_available()

    @pytest.mark.parametrize(
        ("state", "date_field", "days_from_today"),
        [(A.AVAILABLE_FROM, "available_from", 0), (A.OCCUPIED_UNTIL, "occupied_until", -1)],
        ids=["available from today", "occupied until yesterday"],
    )
    def test_a_passed_move_in_date_needs_verification(self, state, date_field, days_from_today):
        listing = make_listing_in(
            P.PUBLISHED,
            last_confirmed_at=days_ago(2),
            availability_state=state,
            **{date_field: today_plus(days_from_today)},
        )

        assert lifecycle.require_verification(listing) is True

        assert history_for(listing).last().reason == "move_in_date_passed"

    def test_a_confirmation_on_the_move_in_day_is_enough(self):
        listing = make_listing_in(
            P.PUBLISHED, availability_state=A.AVAILABLE_FROM, available_from=today_plus(0)
        )

        refused(lifecycle.require_verification, listing, code="not_due")

    def test_a_future_move_in_date_is_not_due(self):
        listing = make_listing_in(
            P.PUBLISHED,
            availability_state=A.AVAILABLE_FROM,
            available_from=today_plus(3),
            last_confirmed_at=days_ago(2),
        )

        refused(lifecycle.require_verification, listing, code="not_due")

    def test_expiry_is_not_due_before_21_days(self):
        refused(
            lifecycle.expire,
            make_listing_in(P.PUBLISHED, last_confirmed_at=days_ago(20)),
            code="not_due",
        )

    def test_an_ops_hold_never_expires_on_its_own(self):
        listing = make_listing_in(
            P.PAUSED, state_reason=R.REPORT_MONEY_ASKED, last_confirmed_at=days_ago(40)
        )

        refused(lifecycle.expire, listing, code="held")

    def test_an_owner_pause_expires(self):
        listing = make_listing_in(
            P.PAUSED, state_reason=R.OWNER_REQUEST, last_confirmed_at=days_ago(21)
        )

        assert lifecycle.expire(listing) is True

        assert (listing.publication_state, listing.state_reason) == (P.EXPIRED, R.NO_CONFIRMATION)

    def test_a_listing_never_confirmed_can_expire(self):
        listing = make_listing_in(P.PUBLISHED, last_confirmed_at=None)

        assert lifecycle.expire(listing) is True


class TestRentedAndRemoved:
    def test_rented_closes_any_open_listing_and_frees_the_home(self, staff):
        listing = make_listing_in(P.IN_REVIEW)

        lifecycle.mark_rented(listing, by=staff, source=S.OWNER_CALL, note="Owner called")

        assert (listing.publication_state, listing.availability_state) == (
            P.CLOSED_RENTED,
            A.RENTED,
        )
        event = events(listing, KIND.RENTED)[0]
        assert (event.source, event.note) == (S.OWNER_CALL, "Owner called")
        assert make_listing(home=listing.home).publication_state == P.DRAFT

    def test_rented_cannot_be_dated_in_the_future(self, staff):
        refused(
            lifecycle.mark_rented,
            make_listing_in(P.PUBLISHED),
            by=staff,
            source=S.OWNER_CALL,
            occurred_at=timezone.now() + timedelta(days=1),
            code="future",
        )

    def test_closed_listings_are_final(self, staff):
        listing = make_listing_in(P.PUBLISHED)
        lifecycle.remove(listing, by=staff, reason=R.DUPLICATE)

        refused(
            lifecycle.confirm_availability,
            listing,
            by=staff,
            source=S.OWNER_CALL,
            state=A.AVAILABLE_NOW,
            code="wrong_state",
        )


class TestSeekerOutcomes:
    def test_available_refreshes_the_confirmation(self, user):
        listing = make_listing_in(P.PUBLISHED, last_confirmed_at=days_ago(3))

        lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.AVAILABLE)

        assert listing.last_confirmed_source == S.SEEKER_OUTCOME
        assert timezone.now() - listing.last_confirmed_at < timedelta(minutes=1)

    def test_available_restores_the_last_confirmed_state(self, staff, user):
        listing = make_listing_in(P.PUBLISHED)
        lifecycle.confirm_availability(
            listing,
            by=staff,
            source=S.OWNER_CALL,
            state=A.AVAILABLE_FROM,
            available_from=today_plus(9),
        )
        set_fields(listing, availability_state=A.VERIFICATION_REQUIRED)

        lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.AVAILABLE)

        assert (listing.availability_state, listing.available_from) == (
            A.AVAILABLE_FROM,
            today_plus(9),
        )

    @pytest.mark.parametrize("last_event", ["move-in date passed", "none"])
    def test_without_a_usable_last_state_it_means_available_now(self, last_event, user):
        listing = make_listing_in(
            P.PUBLISHED,
            availability_state=A.VERIFICATION_REQUIRED,
            last_confirmed_at=days_ago(8),
        )
        if last_event == "move-in date passed":
            AvailabilityEvent.objects.create(
                listing=listing,
                kind=KIND.CONFIRMED,
                source=S.OWNER_CALL,
                availability_state=A.AVAILABLE_FROM,
                available_from=today_plus(-1),
                occurred_at=days_ago(8),
            )

        lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.AVAILABLE)

        assert listing.availability_state == A.AVAILABLE_NOW
        assert listing in Listing.objects.confirmed_available()

    def test_available_does_not_end_an_owner_pause(self, user):
        listing = make_listing_in(
            P.PAUSED,
            state_reason=R.OWNER_REQUEST,
            availability_state=A.TEMPORARILY_UNAVAILABLE,
            last_confirmed_at=days_ago(3),
        )

        lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.AVAILABLE)

        assert (listing.publication_state, listing.availability_state) == (
            P.PAUSED,
            A.TEMPORARILY_UNAVAILABLE,
        )
        assert len(events(listing, KIND.CONFIRMED)) == 1  # still recorded as evidence

    def test_an_older_positive_outcome_changes_nothing(self, user):
        listing = make_listing_in(P.PUBLISHED)
        newest = listing.last_confirmed_at

        lifecycle.record_seeker_outcome(
            listing, seeker=user(), outcome=SeekerOutcome.AVAILABLE, occurred_at=days_ago(2)
        )

        assert (listing.last_confirmed_at, listing.last_confirmed_source) == (newest, S.OWNER_CALL)

    def test_two_different_seekers_saying_rented_pause_it(self, user):
        listing = make_listing_in(P.PUBLISHED)

        lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.RENTED)
        assert listing.publication_state == P.PUBLISHED
        lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.RENTED)

        assert (listing.publication_state, listing.state_reason) == (P.PAUSED, R.RENTED_OUTCOMES)
        assert listing.availability_state == A.VERIFICATION_REQUIRED
        assert len(events(listing, KIND.RENTED)) == 2
        assert len(events(listing, KIND.UNCONFIRMED)) == 1
        pause_row = history_for(listing).last()
        assert (pause_row.action, pause_row.actor) == ("listing.pause", None)

    def test_the_same_seeker_twice_counts_once(self, user):
        listing = make_listing_in(P.PUBLISHED)
        seeker = user()

        for _ in range(2):
            lifecycle.record_seeker_outcome(listing, seeker=seeker, outcome=SeekerOutcome.RENTED)

        assert listing.publication_state == P.PUBLISHED

    def test_reports_four_days_apart_do_not_pause(self, user):
        listing = make_listing_in(P.PUBLISHED)
        lifecycle.record_seeker_outcome(
            listing, seeker=user(), outcome=SeekerOutcome.RENTED, occurred_at=days_ago(4)
        )

        lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.RENTED)

        assert listing.publication_state == P.PUBLISHED

    def test_reports_on_a_held_listing_are_only_recorded(self, user):
        listing = make_listing_in(P.PAUSED, state_reason=R.OPS_HOLD)

        for _ in range(2):
            lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.RENTED)

        assert listing.state_reason == R.OPS_HOLD
        assert len(events(listing, KIND.RENTED)) == 2

    def test_owners_cannot_report_on_their_own_listing(self, user):
        owner = user()
        listing = owned_by(make_listing_in(P.PUBLISHED), owner)

        refused(
            lifecycle.record_seeker_outcome,
            listing,
            seeker=owner,
            outcome=SeekerOutcome.RENTED,
            code="own_listing",
        )

    def test_a_report_dated_in_the_future_is_refused(self, user):
        refused(
            lifecycle.record_seeker_outcome,
            make_listing_in(P.PUBLISHED),
            seeker=user(),
            outcome=SeekerOutcome.RENTED,
            occurred_at=timezone.now() + timedelta(hours=1),
            code="future",
        )


# --- Search, history and audit ---------------------------------------------------------------


def test_search_shows_only_homes_confirmed_in_the_last_7_days():
    shown = [
        make_listing_in(P.PUBLISHED, last_confirmed_at=days_ago(6.9)),
        make_listing_in(
            P.PUBLISHED, availability_state=A.AVAILABLE_FROM, available_from=today_plus(5)
        ),
    ]
    hidden = [
        make_listing_in(P.PUBLISHED, last_confirmed_at=days_ago(7)),
        make_listing_in(P.PUBLISHED, availability_state=A.VERIFICATION_REQUIRED),
        make_listing_in(P.PAUSED),
        make_listing_in(P.DRAFT),
    ]

    found = set(Listing.objects.confirmed_available())

    assert found >= set(shown)
    assert not found & set(hidden)


def test_every_change_is_audited_with_old_and_new_values(staff):
    listing = make_listing_in(P.IN_REVIEW)

    lifecycle.approve(listing, by=staff, note="Looks right")

    row = history_for(listing).get()
    assert (row.action, row.actor, row.note) == ("listing.approve", staff, "Looks right")
    assert row.changes["publication_state"] == ["in_review", "published"]
    assert row.changes["published_at"][0] is None
    assert row.target_type == "listings.listing"
    assert listing.state_changed_at is not None


# --- The 10 scenarios of docs/lifecycle-v1.md §11 ------------------------------------------


class TestScenarios:
    def test_s1_board_digitised_and_published(self, staff):
        listing = make_listing_in(
            P.DRAFT, availability_state=A.UNKNOWN, last_confirmed_at=None, last_confirmed_source=""
        )

        lifecycle.confirm_availability(
            listing, by=staff, source=S.OWNER_CALL, state=A.AVAILABLE_NOW
        )
        lifecycle.submit(listing, by=staff)
        lifecycle.start_review(listing, by=staff)
        lifecycle.approve(listing, by=staff)

        assert listing in Listing.objects.confirmed_available()
        assert len(events(listing)) == 1
        actions = [row.action for row in history_for(listing)]
        assert actions == [
            "listing.confirm_availability",
            "listing.submit",
            "listing.start_review",
            "listing.approve",
        ]

    def test_s2_no_price_at_the_board(self, staff):
        listing = make_listing_in(P.DRAFT, rent_amount=None)
        refused(lifecycle.submit, listing, by=staff, code="incomplete")

        set_fields(listing, rent_amount=14000)
        lifecycle.submit(listing, by=staff)

        assert listing.publication_state == P.SUBMITTED

    def test_s3_blurry_photos_corrected(self, staff):
        listing = make_listing_in(P.IN_REVIEW)

        lifecycle.request_correction(
            listing, by=staff, reason=R.MEDIA_PROBLEM, note="Bedroom 2 is blurry"
        )
        assert listing.state_reason == R.MEDIA_PROBLEM
        lifecycle.submit(listing, by=staff)
        assert listing.state_reason == ""
        lifecycle.start_review(listing, by=staff)
        lifecycle.approve(listing, by=staff)

        assert listing.publication_state == P.PUBLISHED
        correction = history_for(listing).filter(action="listing.request_correction").get()
        assert (correction.reason, correction.note) == (R.MEDIA_PROBLEM, "Bedroom 2 is blurry")

    def test_s4_bait_listing_rejected(self, staff):
        listing = make_listing_in(P.IN_REVIEW)

        lifecycle.reject(listing, by=staff, reason=R.BAIT_OR_FAKE)

        assert (listing.publication_state, listing.state_reason) == (P.REJECTED, R.BAIT_OR_FAKE)
        assert make_listing(home=listing.home).pk  # the home is free again

    def test_s5_silent_owner(self):
        listing = make_listing_in(P.PUBLISHED, last_confirmed_at=days_ago(7))

        assert lifecycle.require_verification(listing) is True
        assert listing not in Listing.objects.confirmed_available()
        set_fields(listing, last_confirmed_at=days_ago(21))
        assert lifecycle.expire(listing) is True
        assert lifecycle.expire(listing) is False

        assert listing.publication_state == P.EXPIRED

    @pytest.mark.parametrize(("expired_days_ago", "result"), [(10, P.PUBLISHED), (40, P.SUBMITTED)])
    def test_s6_owner_comes_back(self, expired_days_ago, result, user):
        owner = user()
        listing = owned_by(
            make_listing_in(
                P.EXPIRED,
                state_reason=R.NO_CONFIRMATION,
                state_changed_at=days_ago(expired_days_ago),
                availability_state=A.VERIFICATION_REQUIRED,
                last_confirmed_at=days_ago(expired_days_ago + 21),
            ),
            owner,
        )

        lifecycle.confirm_availability(listing, by=owner, source=S.OWNER_APP, state=A.AVAILABLE_NOW)

        assert (listing.publication_state, listing.state_reason) == (result, "")

    def test_s7_two_seekers_say_already_rented(self, staff, user):
        owner = user()
        listing = owned_by(make_listing_in(P.PUBLISHED), owner)
        for _ in range(2):
            lifecycle.record_seeker_outcome(listing, seeker=user(), outcome=SeekerOutcome.RENTED)
        assert listing not in Listing.objects.confirmed_available()

        lifecycle.confirm_availability(listing, by=owner, source=S.OWNER_APP, state=A.AVAILABLE_NOW)
        assert listing.publication_state == P.PAUSED  # our team checks first
        lifecycle.resume(listing, by=staff)

        assert listing in Listing.objects.confirmed_available()

    def test_s8_money_asked_report(self, staff):
        listing = make_listing_in(P.PUBLISHED)

        lifecycle.pause(listing, by=None, reason=R.REPORT_MONEY_ASKED)
        assert listing not in Listing.objects.confirmed_available()
        lifecycle.remove(listing, by=staff, reason=R.FRAUD)

        assert (listing.publication_state, listing.state_reason) == (P.REMOVED, R.FRAUD)

    def test_s9_not_my_home(self, staff):
        listing = make_listing_in(P.PUBLISHED)

        lifecycle.remove(listing, by=staff, reason=R.NOT_OWNER_CLAIM)

        refused(lifecycle.resume, listing, by=staff, code="wrong_state")

    def test_s10_re_letting_next_year(self, user):
        owner = user()
        listing = owned_by(make_listing_in(P.PUBLISHED), owner)

        lifecycle.mark_rented(listing, by=owner, source=S.OWNER_APP)
        next_year = make_listing(home=listing.home)

        assert next_year.publication_state == P.DRAFT
        assert len(events(listing, KIND.RENTED)) == 1  # the old history stays
