"""Listing lifecycle: the ONLY code that changes a listing's states (docs/lifecycle-v1.md).

Two state fields:
- publication_state: who can see the listing (draft, review, published, paused, expired, closed);
- availability_state: is the home free, and how fresh is that news.

Every action below:
1. locks the listing row, so two actions at once run one after the other;
2. checks who is acting and from which state. An illegal action raises TransitionError and
   changes nothing;
3. changes the listing and writes its history in the same transaction: AvailabilityEvent
   (availability evidence) and AuditLog (who changed what, and why).

`by` is the acting user, or None for the system (timers, WhatsApp button replies, reports).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core import audit
from apps.listings.freshness import (
    CONFIRMATION_VALID,
    EXPIRE_AFTER,
    REACTIVATE_WITHOUT_REVIEW,
    RENTED_REPORTS_TO_PAUSE,
    RENTED_REPORTS_WINDOW,
)
from apps.listings.models import (
    AVAILABLE_STATES,
    CLOSED_PUBLICATION_STATES,
    SYSTEM_SOURCE,
    AvailabilityEvent,
    AvailabilityEventKind,
    AvailabilityState,
    ConfirmationSource,
    ListerRole,
    Listing,
    ListingType,
    PublicationState,
    StateReason,
)
from apps.listings.signals import listing_approved, listing_closed
from apps.media.completeness import describe as describe_media
from apps.media.completeness import missing_media_items

# A confirmation dated this far ahead is refused (clocks differ a little between devices).
_CLOCK_SKEW = timedelta(minutes=5)


class TransitionError(Exception):
    """The lifecycle rules don't allow this action. Nothing was changed.

    `missing` (only for code "incomplete") lists what is still needed as item codes for
    screens, e.g. [{"code": "rent_amount"}, {"code": "photos", "count": 2}] (copy deck
    `missing.*`); the message says the same in staff English."""

    def __init__(self, message: str, *, code: str, missing: list[dict] | None = None):
        super().__init__(message)
        self.code = code
        self.missing = missing or []


class Actor(enum.StrEnum):
    STAFF = "staff"
    OWNER = "owner"
    SYSTEM = "system"


class SeekerOutcome(enum.StrEnum):
    AVAILABLE = "available"
    RENTED = "rented"


@dataclass(frozen=True)
class Rule:
    from_states: frozenset[str]
    actors: frozenset[Actor]


STAFF, OWNER, SYSTEM = Actor.STAFF, Actor.OWNER, Actor.SYSTEM
OPEN_STATES = frozenset(PublicationState) - frozenset(CLOSED_PUBLICATION_STATES)

# The transition table (docs/lifecycle-v1.md §4): who may act, and from which states.
RULES: dict[str, Rule] = {
    # SYSTEM sends, checks and shows a home posted on the website (ADR-0011 D-64): the
    # automatic checks in apps/posting/checks.py, only when every check passes.
    "submit": Rule(
        frozenset({PublicationState.DRAFT, PublicationState.NEEDS_CORRECTION}),
        frozenset({STAFF, OWNER, SYSTEM}),
    ),
    "start_review": Rule(frozenset({PublicationState.SUBMITTED}), frozenset({STAFF, SYSTEM})),
    "request_correction": Rule(frozenset({PublicationState.IN_REVIEW}), frozenset({STAFF})),
    "reject": Rule(frozenset({PublicationState.IN_REVIEW}), frozenset({STAFF})),
    "approve": Rule(frozenset({PublicationState.IN_REVIEW}), frozenset({STAFF, SYSTEM})),
    "confirm_availability": Rule(OPEN_STATES, frozenset({STAFF, OWNER, SYSTEM})),
    "pause": Rule(frozenset({PublicationState.PUBLISHED}), frozenset({STAFF, OWNER, SYSTEM})),
    "resume": Rule(frozenset({PublicationState.PAUSED}), frozenset({STAFF})),
    "require_verification": Rule(frozenset({PublicationState.PUBLISHED}), frozenset({SYSTEM})),
    "expire": Rule(
        frozenset({PublicationState.PUBLISHED, PublicationState.PAUSED}), frozenset({SYSTEM})
    ),
    "mark_rented": Rule(OPEN_STATES, frozenset({STAFF, OWNER, SYSTEM})),
    "remove": Rule(OPEN_STATES, frozenset({STAFF, OWNER, SYSTEM})),
    "record_seeker_outcome": Rule(
        frozenset({PublicationState.PUBLISHED, PublicationState.PAUSED, PublicationState.EXPIRED}),
        frozenset({SYSTEM}),
    ),
}

# Who may report which confirmation source (seekers only through record_seeker_outcome).
SOURCES_BY_ACTOR: dict[Actor, frozenset[str]] = {
    STAFF: frozenset(
        {
            ConfirmationSource.OWNER_CALL,
            ConfirmationSource.OWNER_WHATSAPP,
            ConfirmationSource.FIELD_VISIT,
            ConfirmationSource.OPS_CALL,
        }
    ),
    OWNER: frozenset({ConfirmationSource.OWNER_APP}),
    SYSTEM: frozenset({ConfirmationSource.OWNER_WHATSAPP}),
}
CORRECTION_REASONS = frozenset(
    {
        StateReason.MISSING_DETAILS,
        StateReason.MEDIA_PROBLEM,
        StateReason.PRICE_OR_TERMS,
        StateReason.WORDING,
        StateReason.OTHER,
    }
)
REJECT_REASONS = frozenset(
    {
        StateReason.NOT_AVAILABLE,
        StateReason.OUT_OF_AREA,
        StateReason.BAIT_OR_FAKE,
        StateReason.DISCRIMINATORY,
        StateReason.DUPLICATE,
        StateReason.LISTER_UNREACHABLE,
        StateReason.OTHER,
    }
)
PAUSE_REASONS_BY_ACTOR: dict[Actor, frozenset[str]] = {
    OWNER: frozenset({StateReason.OWNER_REQUEST}),
    STAFF: frozenset(
        {StateReason.OWNER_REQUEST, StateReason.OPS_HOLD, StateReason.REPORT_MONEY_ASKED}
    ),
    SYSTEM: frozenset(
        {StateReason.OWNER_REQUEST, StateReason.RENTED_OUTCOMES, StateReason.REPORT_MONEY_ASKED}
    ),
}
REMOVE_REASONS_BY_ACTOR: dict[Actor, frozenset[str]] = {
    OWNER: frozenset({StateReason.OWNER_WITHDREW}),
    # A shared home the owner turned down on WhatsApp, or never answered for (ADR-0011 D-62).
    SYSTEM: frozenset(
        {
            StateReason.NOT_OWNER_CLAIM,
            StateReason.NOT_AVAILABLE,
            StateReason.LISTER_UNREACHABLE,
        }
    ),
    STAFF: frozenset(
        {
            StateReason.OWNER_WITHDREW,
            StateReason.NOT_OWNER_CLAIM,
            StateReason.FRAUD,
            StateReason.DUPLICATE,
            StateReason.POLICY_VIOLATION,
            StateReason.OTHER,
        }
    ),
}
# The permission a STAFF member needs for each action (roles: apps/ops/roles.py, P3-I07).
# Passing on the owner's own wish (pause on request, withdrawal) is availability work, so
# the field team may do it; an ops hold or a removal for fraud needs a stronger role.
STAFF_PERMISSIONS: dict[str, str] = {
    "submit": "listings.submit_listing",
    "start_review": "listings.review_listing",
    "request_correction": "listings.review_listing",
    "reject": "listings.review_listing",
    "approve": "listings.review_listing",
    "confirm_availability": "listings.update_availability",
    "mark_rented": "listings.update_availability",
    "pause": "listings.hold_listing",
    "resume": "listings.hold_listing",
    "remove": "listings.remove_listing",
}
OWNER_WISH_REASONS = frozenset({StateReason.OWNER_REQUEST, StateReason.OWNER_WITHDREW})


def staff_permission(action: str, reason: str = "") -> str | None:
    """The permission a staff member needs for `action` (with this `reason`), or None."""
    if action in ("pause", "remove") and reason in OWNER_WISH_REASONS:
        return "listings.update_availability"
    return STAFF_PERMISSIONS.get(action)


# Where an owner's own pause came from, by who passed it on.
_OWNER_SOURCE = {
    OWNER: ConfirmationSource.OWNER_APP,
    SYSTEM: ConfirmationSource.OWNER_WHATSAPP,
    STAFF: ConfirmationSource.OWNER_CALL,
}


# --- Review ---------------------------------------------------------------------------


def submit(listing: Listing, *, by: User | None) -> Listing:
    """Send a draft (or a corrected listing) to review."""
    with transaction.atomic():
        _lock(listing)
        _check(listing, "submit", by)
        _require_complete(listing)
        fields = {"publication_state": PublicationState.SUBMITTED, "state_reason": ""}
        _apply(listing, "submit", by, fields)
    return listing


def start_review(listing: Listing, *, by: User | None) -> Listing:
    with transaction.atomic():
        _lock(listing)
        _check(listing, "start_review", by)
        _apply(listing, "start_review", by, {"publication_state": PublicationState.IN_REVIEW})
    return listing


def request_correction(
    listing: Listing, *, by: User | None, reason: str, note: str = "", voice_note: str = ""
) -> Listing:
    """Send back to fix. `voice_note`: the public id of the reviewer's spoken note (P3-I17,
    checked by the caller), kept in the same audit row as the reason and the typed note."""
    with transaction.atomic():
        _lock(listing)
        _check(listing, "request_correction", by)
        _require_reason(reason, CORRECTION_REASONS)
        fields = {"publication_state": PublicationState.NEEDS_CORRECTION, "state_reason": reason}
        extra = {"voice_note": voice_note} if voice_note else None
        _apply(listing, "request_correction", by, fields, reason=reason, note=note, extra=extra)
    return listing


def reject(listing: Listing, *, by: User | None, reason: str, note: str = "") -> Listing:
    """Final no. The home can be listed again (a closed state)."""
    with transaction.atomic():
        _lock(listing)
        _check(listing, "reject", by)
        _require_reason(reason, REJECT_REASONS)
        fields = {"publication_state": PublicationState.REJECTED, "state_reason": reason}
        _apply(listing, "reject", by, fields, reason=reason, note=note)
        listing_closed.send(sender=Listing, listing=listing, reason=reason, by=by)
    return listing


def approve(listing: Listing, *, by: User | None, note: str = "") -> Listing:
    """Publish. Needs the map pin and a confirmation at most CONFIRMATION_VALID old."""
    with transaction.atomic():
        _lock(listing)
        _check(listing, "approve", by)
        _require_complete(listing)
        if listing.home.location is None:
            raise TransitionError("Put the home's map pin first.", code="no_location")
        now = timezone.now()
        if not _confirmed_since(listing, now - CONFIRMATION_VALID):
            raise TransitionError(
                "Availability was not confirmed in the last 7 days. Confirm it again first.",
                code="confirmation_too_old",
            )
        fields: dict = {"publication_state": PublicationState.PUBLISHED, "state_reason": ""}
        if listing.published_at is None:
            fields["published_at"] = now
        _apply(listing, "approve", by, fields, note=note)
        listing_approved.send(sender=Listing, listing=listing, by=by)
    return listing


# --- Availability ---------------------------------------------------------------------


def confirm_availability(
    listing: Listing,
    *,
    by: User | None,
    source: str,
    state: str,
    available_from: date | None = None,
    occupied_until: date | None = None,
    occurred_at: datetime | None = None,
    note: str = "",
) -> Listing:
    """Record that the home is available (the main freshness signal).

    Also ends an owner's pause, and brings back an expired listing (published again within
    REACTIVATE_WITHOUT_REVIEW, otherwise back to review). An older report than the newest one
    is kept in the history but changes nothing.
    """
    now = timezone.now()
    occurred_at = occurred_at or now
    _validate_confirmation(state, available_from, occupied_until, occurred_at, now)
    available_from = available_from if state == AvailabilityState.AVAILABLE_FROM else None
    occupied_until = occupied_until if state == AvailabilityState.OCCUPIED_UNTIL else None
    with transaction.atomic():
        _lock(listing)
        actor = _check(listing, "confirm_availability", by)
        if source not in SOURCES_BY_ACTOR[actor]:
            raise TransitionError("This source can't be reported by you.", code="bad_source")
        _event(
            listing,
            by,
            AvailabilityEventKind.CONFIRMED,
            source,
            state=state,
            available_from=available_from,
            occupied_until=occupied_until,
            occurred_at=occurred_at,
            note=note,
        )
        if _is_newest(listing, occurred_at):
            fields = {
                "availability_state": state,
                "available_from": available_from,
                "occupied_until": occupied_until,
                "last_confirmed_at": occurred_at,
                "last_confirmed_source": source,
                **_publication_after_confirmation(listing, now),
            }
            _apply(listing, "confirm_availability", by, fields, note=note)
    return listing


def mark_rented(
    listing: Listing,
    *,
    by: User | None,
    source: str,
    occurred_at: datetime | None = None,
    note: str = "",
) -> Listing:
    """The home is rented: close the listing (from any open state)."""
    now = timezone.now()
    occurred_at = occurred_at or now
    _require_not_future(occurred_at, now)
    with transaction.atomic():
        _lock(listing)
        actor = _check(listing, "mark_rented", by)
        if source not in SOURCES_BY_ACTOR[actor]:
            raise TransitionError("This source can't be reported by you.", code="bad_source")
        fields = {
            "publication_state": PublicationState.CLOSED_RENTED,
            "availability_state": AvailabilityState.RENTED,
            "state_reason": "",
        }
        _apply(listing, "mark_rented", by, fields, note=note)
        _event(
            listing, by, AvailabilityEventKind.RENTED, source, occurred_at=occurred_at, note=note
        )
    return listing


def record_seeker_outcome(
    listing: Listing,
    *,
    seeker: User,
    outcome: SeekerOutcome,
    occurred_at: datetime | None = None,
) -> Listing:
    """A seeker's check-in after contacting the owner (the outcome loop, P4-I05).

    "available" is evidence: it refreshes the confirmation, and brings a listing that needs
    verification back to its last confirmed state. "rented" is recorded; when
    RENTED_REPORTS_TO_PAUSE different seekers say so within RENTED_REPORTS_WINDOW, a
    published listing is paused for the owner and our team to check.
    """
    now = timezone.now()
    occurred_at = occurred_at or now
    _require_not_future(occurred_at, now)
    with transaction.atomic():
        _lock(listing)
        _check(listing, "record_seeker_outcome", None)
        if listing.lister is not None and listing.lister.user_id == seeker.pk:
            raise TransitionError("Owners can't report on their own listing.", code="own_listing")
        if outcome == SeekerOutcome.RENTED:
            _event(
                listing,
                seeker,
                AvailabilityEventKind.RENTED,
                ConfirmationSource.SEEKER_OUTCOME,
                occurred_at=occurred_at,
            )
            if listing.publication_state == PublicationState.PUBLISHED and _rented_reports(
                listing, now
            ):
                _pause(listing, None, SYSTEM, StateReason.RENTED_OUTCOMES, "", now)
        else:
            _record_positive_outcome(listing, seeker, occurred_at)
    return listing


# --- Visibility -----------------------------------------------------------------------


def pause(listing: Listing, *, by: User | None, reason: str, note: str = "") -> Listing:
    """Hide a published listing for now (owner, ops hold, P0 report, rented outcomes)."""
    with transaction.atomic():
        _lock(listing)
        actor = _check(listing, "pause", by, reason=reason)
        _require_reason(reason, PAUSE_REASONS_BY_ACTOR[actor])
        _pause(listing, by, actor, reason, note, timezone.now())
    return listing


def resume(listing: Listing, *, by: User | None, note: str = "") -> Listing:
    """Staff end a hold. An owner's own pause ends only with the owner's confirmation."""
    with transaction.atomic():
        _lock(listing)
        _check(listing, "resume", by)
        if listing.state_reason == StateReason.OWNER_REQUEST:
            raise TransitionError(
                "The owner paused this listing. It comes back when the owner confirms it.",
                code="owner_paused",
            )
        fields = {"publication_state": PublicationState.PUBLISHED, "state_reason": ""}
        _apply(listing, "resume", by, fields, note=note)
    return listing


def require_verification(listing: Listing) -> bool:
    """Timer (P4-I06): take an unconfirmed listing out of search. Safe to run twice.

    Due when the last confirmation is CONFIRMATION_VALID old, or when the move-in date has
    passed with no confirmation since. Returns False if it was already marked.
    """
    with transaction.atomic():
        _lock(listing)
        if (
            listing.publication_state == PublicationState.PUBLISHED
            and listing.availability_state == AvailabilityState.VERIFICATION_REQUIRED
        ):
            return False
        _check(listing, "require_verification", None)
        now = timezone.now()
        reason = _verification_due(listing, now)
        if reason is None:
            raise TransitionError("Confirmed recently; nothing to do yet.", code="not_due")
        fields = {"availability_state": AvailabilityState.VERIFICATION_REQUIRED}
        _apply(listing, "require_verification", None, fields, reason=reason)
        _event(listing, None, AvailabilityEventKind.UNCONFIRMED, SYSTEM_SOURCE, occurred_at=now)
    return True


def expire(listing: Listing) -> bool:
    """Timer (P4-I06): unpublish after EXPIRE_AFTER without a confirmation. Safe to run twice.

    Returns False if it was already expired. Listings held by our team never expire on their
    own.
    """
    with transaction.atomic():
        _lock(listing)
        if listing.publication_state == PublicationState.EXPIRED:
            return False
        _check(listing, "expire", None)
        if (
            listing.publication_state == PublicationState.PAUSED
            and listing.state_reason != StateReason.OWNER_REQUEST
        ):
            raise TransitionError("Held by our team; it doesn't expire.", code="held")
        if _confirmed_since(listing, timezone.now() - EXPIRE_AFTER):
            raise TransitionError("Confirmed recently; nothing to do yet.", code="not_due")
        reason = StateReason.NO_CONFIRMATION
        fields = {"publication_state": PublicationState.EXPIRED, "state_reason": reason}
        _apply(listing, "expire", None, fields, reason=reason)
    return True


def remove(listing: Listing, *, by: User | None, reason: str, note: str = "") -> Listing:
    """Take a listing down for good (owner withdrew, "not my home", fraud, ...)."""
    with transaction.atomic():
        _lock(listing)
        actor = _check(listing, "remove", by, reason=reason)
        _require_reason(reason, REMOVE_REASONS_BY_ACTOR[actor])
        fields = {"publication_state": PublicationState.REMOVED, "state_reason": reason}
        _apply(listing, "remove", by, fields, reason=reason, note=note)
        listing_closed.send(sender=Listing, listing=listing, reason=reason, by=by)
    return listing


# --- Helpers --------------------------------------------------------------------------


def _lock(listing: Listing) -> None:
    """Reload the listing with a row lock that lasts until the transaction ends."""
    listing.refresh_from_db(from_queryset=Listing.objects.select_for_update())


def _actor(listing: Listing, by: User | None) -> Actor | None:
    if by is None:
        return SYSTEM
    if not by.is_active:
        return None
    if by.is_staff:
        return STAFF
    if listing.lister is not None and listing.lister.user_id == by.pk:
        return OWNER
    return None


def _check(listing: Listing, action: str, by: User | None, *, reason: str = "") -> Actor:
    rule = RULES[action]
    actor = _actor(listing, by)
    words = action.replace("_", " ")
    if actor not in rule.actors:
        raise TransitionError(f"You can't {words} this listing.", code="not_allowed")
    permission = staff_permission(action, reason) if actor == STAFF else None
    if permission and not by.has_perm(permission):
        raise TransitionError(
            f"Your staff role doesn't allow you to {words} listings.", code="no_role"
        )
    if listing.publication_state not in rule.from_states:
        state = listing.get_publication_state_display().lower()
        raise TransitionError(f"Can't {words} a listing that is {state}.", code="wrong_state")
    return actor


def _require_reason(reason: str, allowed: frozenset[str]) -> None:
    if reason not in allowed:
        raise TransitionError(f"{reason!r} is not a valid reason here.", code="bad_reason")


_FIELD_WORDS = {
    "lister": "lister",
    "rent_amount": "rent amount",
    "lease_amount": "lease amount",
    "broker_fee": "the broker's fee (0 = no fee)",
    "availability": "availability (ask the owner)",
}


def missing_for_submit(listing: Listing) -> list[dict]:
    """What `submit` (and `approve`) still needs, as item codes (copy deck `missing.*`); empty
    = ready."""
    items: list[dict] = []
    if listing.lister_id is None:
        items.append({"code": "lister"})
    if listing.listing_type == ListingType.RENT and not listing.rent_amount:
        items.append({"code": "rent_amount"})
    if listing.listing_type == ListingType.LEASE and not listing.lease_amount:
        items.append({"code": "lease_amount"})
    # D-47 (P4-I13): a broker's home is sent and shown only with its fee known; 0 = no fee.
    if listing.lister_role == ListerRole.BROKER and listing.brokerage_amount is None:
        items.append({"code": "broker_fee"})
    if listing.availability_state not in AVAILABLE_STATES:
        items.append({"code": "availability"})
    # Board photo + photos (P3-I05; per-room rules: P2-D06).
    return items + missing_media_items(listing)


def _require_complete(listing: Listing) -> None:
    missing = missing_for_submit(listing)
    if missing:
        words = [_FIELD_WORDS.get(item["code"]) or describe_media(item) for item in missing]
        raise TransitionError(
            "Fill in first: " + ", ".join(words) + ".", code="incomplete", missing=missing
        )


def _require_not_future(occurred_at: datetime, now: datetime) -> None:
    if occurred_at > now + _CLOCK_SKEW:
        raise TransitionError("That time is in the future.", code="future")


def _validate_confirmation(
    state: str,
    available_from: date | None,
    occupied_until: date | None,
    occurred_at: datetime,
    now: datetime,
) -> None:
    if state not in AVAILABLE_STATES:
        raise TransitionError(
            "Confirm one of: available now, available from a date, occupied until a date.",
            code="bad_state",
        )
    today = timezone.localdate(now)
    if state == AvailabilityState.AVAILABLE_FROM and not (
        available_from and available_from > today
    ):
        raise TransitionError("'Available from' needs a future date.", code="bad_date")
    if state == AvailabilityState.OCCUPIED_UNTIL and not (
        occupied_until and occupied_until >= today
    ):
        raise TransitionError("'Occupied until' needs today's date or later.", code="bad_date")
    _require_not_future(occurred_at, now)


def _confirmed_since(listing: Listing, moment: datetime) -> bool:
    return listing.last_confirmed_at is not None and listing.last_confirmed_at > moment


def _is_newest(listing: Listing, occurred_at: datetime) -> bool:
    return listing.last_confirmed_at is None or occurred_at >= listing.last_confirmed_at


def _publication_after_confirmation(listing: Listing, now: datetime) -> dict:
    state = listing.publication_state
    if state == PublicationState.PAUSED and listing.state_reason == StateReason.OWNER_REQUEST:
        return {"publication_state": PublicationState.PUBLISHED, "state_reason": ""}
    if state == PublicationState.EXPIRED:
        if now - (listing.state_changed_at or now) <= REACTIVATE_WITHOUT_REVIEW:
            return {"publication_state": PublicationState.PUBLISHED, "state_reason": ""}
        # Expired long ago: the details may be out of date, so it goes through review again.
        return {"publication_state": PublicationState.SUBMITTED, "state_reason": ""}
    return {}


def _verification_due(listing: Listing, now: datetime) -> str | None:
    if not _confirmed_since(listing, now - CONFIRMATION_VALID):
        return "no_recent_confirmation"
    move_in = _move_in_date(listing)
    confirmed_on = timezone.localdate(listing.last_confirmed_at)
    if move_in is not None and move_in <= timezone.localdate(now) and confirmed_on < move_in:
        return "move_in_date_passed"
    return None


def _move_in_date(listing: Listing) -> date | None:
    if listing.availability_state == AvailabilityState.AVAILABLE_FROM:
        return listing.available_from
    if listing.availability_state == AvailabilityState.OCCUPIED_UNTIL:
        return listing.occupied_until + timedelta(days=1)
    return None


def _rented_reports(listing: Listing, now: datetime) -> bool:
    reporters = (
        AvailabilityEvent.objects.filter(
            listing=listing,
            kind=AvailabilityEventKind.RENTED,
            source=ConfirmationSource.SEEKER_OUTCOME,
            occurred_at__gte=now - RENTED_REPORTS_WINDOW,
        )
        .values("actor")
        .distinct()
        .count()
    )
    return reporters >= RENTED_REPORTS_TO_PAUSE


def _record_positive_outcome(listing: Listing, seeker: User, occurred_at: datetime) -> None:
    current = listing.availability_state
    if current in AVAILABLE_STATES:
        state, available_from, occupied_until = (
            current,
            listing.available_from,
            listing.occupied_until,
        )
    else:
        state, available_from, occupied_until = _last_confirmed_snapshot(listing)
    _event(
        listing,
        seeker,
        AvailabilityEventKind.CONFIRMED,
        ConfirmationSource.SEEKER_OUTCOME,
        state=state,
        available_from=available_from,
        occupied_until=occupied_until,
        occurred_at=occurred_at,
    )
    # An owner's pause stays; older news changes nothing.
    refreshable = current in AVAILABLE_STATES or current == AvailabilityState.VERIFICATION_REQUIRED
    if refreshable and _is_newest(listing, occurred_at):
        fields = {
            "availability_state": state,
            "available_from": available_from,
            "occupied_until": occupied_until,
            "last_confirmed_at": occurred_at,
            "last_confirmed_source": ConfirmationSource.SEEKER_OUTCOME,
        }
        _apply(listing, "record_seeker_outcome", None, fields)


def _last_confirmed_snapshot(listing: Listing) -> tuple[str, date | None, date | None]:
    """The availability of the newest confirmation, with a passed date read as 'now'."""
    event = (
        listing.availability_events.filter(kind=AvailabilityEventKind.CONFIRMED)
        .order_by("-occurred_at", "-pk")
        .first()
    )
    if event is None:
        return AvailabilityState.AVAILABLE_NOW, None, None
    today = timezone.localdate()
    date_passed = (
        event.availability_state == AvailabilityState.AVAILABLE_FROM
        and event.available_from <= today
    ) or (
        event.availability_state == AvailabilityState.OCCUPIED_UNTIL
        and event.occupied_until < today
    )
    if date_passed:
        return AvailabilityState.AVAILABLE_NOW, None, None
    return event.availability_state, event.available_from, event.occupied_until


def _pause(
    listing: Listing, by: User | None, actor: Actor, reason: str, note: str, now: datetime
) -> None:
    fields: dict = {"publication_state": PublicationState.PAUSED, "state_reason": reason}
    event = None
    if reason == StateReason.OWNER_REQUEST:
        fields["availability_state"] = AvailabilityState.TEMPORARILY_UNAVAILABLE
        event = (AvailabilityEventKind.TEMPORARILY_UNAVAILABLE, _OWNER_SOURCE[actor])
    elif reason == StateReason.RENTED_OUTCOMES:
        fields["availability_state"] = AvailabilityState.VERIFICATION_REQUIRED
        event = (AvailabilityEventKind.UNCONFIRMED, SYSTEM_SOURCE)
    _apply(listing, "pause", by, fields, reason=reason, note=note)
    if event is not None:
        _event(listing, by, event[0], event[1], occurred_at=now, note=note)


def _apply(
    listing: Listing,
    action: str,
    by: User | None,
    fields: dict,
    *,
    reason: str = "",
    note: str = "",
    extra: dict | None = None,
) -> None:
    """Change the listing's fields and write one audit row with [old, new] per changed field
    (+ `extra`: facts of this step that are not fields, e.g. the id of a spoken note)."""
    changes = {}
    for name, value in fields.items():
        old = getattr(listing, name)
        if old != value:
            changes[name] = [old, value]
            setattr(listing, name, value)
    if not changes:
        return
    update_fields = [*changes, "updated_at"]
    if "publication_state" in changes:
        listing.state_changed_at = timezone.now()
        update_fields.append("state_changed_at")
    listing.save(update_fields=update_fields)
    audit.record(
        actor=by,
        action=f"listing.{action}",
        target=listing,
        changes={**changes, **(extra or {})},
        reason=reason,
        note=note,
    )


def _event(
    listing: Listing,
    by: User | None,
    kind: str,
    source: str,
    *,
    occurred_at: datetime,
    state: str | None = None,
    available_from: date | None = None,
    occupied_until: date | None = None,
    note: str = "",
) -> None:
    """Append one availability event. Without `state`, it records the listing's current one."""
    if state is None:
        state = listing.availability_state
        available_from, occupied_until = listing.available_from, listing.occupied_until
    AvailabilityEvent.objects.create(
        listing=listing,
        kind=kind,
        source=source,
        availability_state=state,
        available_from=available_from,
        occupied_until=occupied_until,
        actor=by,
        occurred_at=occurred_at,
        note=note,
    )
