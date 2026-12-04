"""The simple review screen (task P3-I11, the F5 designs): one home at a time.

What a reviewer needs to decide is read here as codes and numbers; the screen turns them into
the copy deck's words (D-36). Every button becomes the same call as in the back office:
apps/listings/lifecycle.py for each state change, apps/ops/verification.py for checks. So the
roles and the audit stay exactly as they are (ADR-0006). Opening the board photo or the voice
note, and showing the owner's number, are logged like in the back office; their links and the
number never come with the home itself, and neither does the exact pin.
"""

from __future__ import annotations

from datetime import date

from django.core.exceptions import PermissionDenied
from django.db.models import CharField, F, OuterRef, QuerySet, Subquery
from django.db.models.functions import Cast, Coalesce
from django.http import Http404
from django.utils import timezone

from apps.accounts.models import User
from apps.core import audit
from apps.core.models import AuditLog
from apps.geo.localities import pin_problem
from apps.listings import lifecycle
from apps.listings.freshness import CONFIRMATION_VALID
from apps.listings.models import (
    AvailabilityState,
    ConfirmationSource,
    Listing,
    PublicationState,
    StateReason,
)
from apps.media import pipeline
from apps.media.models import ListingMedia, MediaKind, MediaStatus
from apps.ops import verification
from apps.ops.checks import other_homes_as_owner, possible_duplicate_homes
from apps.ops.console import open_private_media
from apps.ops.models import DocumentType, VerificationResult
from apps.ops.review import allowed_reasons
from apps.posting.models import Post

WAITING_STATES = (PublicationState.SUBMITTED, PublicationState.IN_REVIEW)
# Plan §9.2 step 6: a photo taken more than ~150 m from the pin is worth a look [E].
FAR_PHOTO_M = 150
QUEUE_ROWS = 50  # F5-01 lists the oldest; a team of 3 rarely has more waiting
# The order of the reason chips (F5-04, F5-05 and the remove screen), as designed.
CORRECTION_ORDER = (
    StateReason.MISSING_DETAILS,
    StateReason.MEDIA_PROBLEM,
    StateReason.PRICE_OR_TERMS,
    StateReason.WORDING,
    StateReason.OTHER,
)
REJECT_ORDER = (
    StateReason.NOT_AVAILABLE,
    StateReason.OUT_OF_AREA,
    StateReason.BAIT_OR_FAKE,
    StateReason.DISCRIMINATORY,
    StateReason.DUPLICATE,
    StateReason.LISTER_UNREACHABLE,
    StateReason.OTHER,
)
REMOVE_ORDER = (
    StateReason.OWNER_WITHDREW,
    StateReason.NOT_OWNER_CLAIM,
    StateReason.FRAUD,
    StateReason.DUPLICATE,
    StateReason.POLICY_VIOLATION,
    StateReason.OTHER,
)
HOME_FIELDS = (
    "bhk",
    "home_type",
    "floor_number",
    "water_sources",
    "water_24x7",
    "has_bike_parking",
    "has_car_parking",
)
LISTING_FIELDS = (
    "listing_type",
    "lister_role",
    "source",
    "rent_amount",
    "lease_amount",
    "lease_term_months",
    "deposit_amount",
    "maintenance_amount",
    "brokerage_amount",
    "painting_charge_amount",
    "other_charges_amount",
    "notice_period_months",
    "lock_in_months",
    "furnishing",
    "tenant_types",
    "food_preference",
    "pets_allowed",
    "max_occupants",
    "viewing_keys_with",
    "viewing_times",
)


class ReviewError(Exception):
    """The screen asked for something that doesn't exist or isn't allowed. Nothing changed."""

    def __init__(self, message: str, *, code: str, status: int):
        super().__init__(message)
        self.code, self.status = code, status


# --- The queue (F5-01) -------------------------------------------------------------------------


def waiting() -> QuerySet[Listing]:
    """Homes waiting for a reviewer, the longest-waiting first. `sent_at` = when the team last
    sent it (opening a home starts its review, which must not move it in the list)."""
    sent = (
        AuditLog.objects.filter(
            target_type=Listing._meta.label_lower,
            target_id=Cast(OuterRef("pk"), CharField()),
            action="listing.submit",
        )
        .order_by("-created_at")
        .values("created_at")[:1]
    )
    return (
        Listing.objects.filter(publication_state__in=WAITING_STATES)
        .annotate(sent_at=Coalesce(Subquery(sent), F("state_changed_at"), F("created_at")))
        .select_related("home__locality", "created_by")
        .order_by("sent_at", "pk")
    )


def _minutes_since(moment) -> int:
    return max(0, int((timezone.now() - moment).total_seconds() // 60)) if moment else 0


def _staff_name(user: User | None) -> str:
    return (user.first_name or user.get_username()) if user else ""


def _posted_by(listings: list[Listing]) -> dict[int, str]:
    """{listing pk: the poster's relation} for homes posted on the website (ADR-0011)."""
    return dict(Post.objects.filter(listing__in=listings).values_list("listing_id", "relation"))


def queue_json() -> dict:
    homes = list(waiting()[:QUEUE_ROWS])
    posted = _posted_by(homes)
    return {
        "count": waiting().count(),
        "oldest_minutes": _minutes_since(homes[0].sent_at) if homes else None,
        "homes": [
            {
                "id": listing.public_id,
                "bhk": listing.home.bhk,
                "area": listing.home.locality.name,
                # A home posted on the website: who posted it (the owner, a tenant, a
                # neighbour), never the poster's account name.
                "posted": posted.get(listing.pk, ""),
                "added_by": "" if listing.pk in posted else _staff_name(listing.created_by),
                "waiting_minutes": _minutes_since(listing.sent_at),
                "state": listing.publication_state,
            }
            for listing in homes
        ],
    }


def find(listing_id: str) -> Listing:
    listing = (
        Listing.objects.select_related("home__locality", "lister", "created_by")
        .filter(public_id=listing_id)
        .first()
    )
    if listing is None:
        raise ReviewError("No such home.", code="not_found", status=404)
    return listing


def position(listing: Listing) -> dict:
    ids = list(waiting().values_list("pk", flat=True))
    n = ids.index(listing.pk) + 1 if listing.pk in ids else None
    return {"n": n, "total": len(ids)}


# --- One home (F5-02, F5-03) -------------------------------------------------------------------


def open_home(listing: Listing, *, by: User) -> Listing:
    """The reviewer opens a home: its review starts (the field team sees "Being checked")."""
    if listing.publication_state == PublicationState.SUBMITTED:
        lifecycle.start_review(listing, by=by)
    elif listing.publication_state != PublicationState.IN_REVIEW:
        raise lifecycle.TransitionError("Not waiting for review any more.", code="wrong_state")
    return listing


def _shown(listing: Listing) -> list[ListingMedia]:
    """What seekers will see once it is shown: ready photos and clips the owner allows."""
    return list(listing.media.public())


def _team_only(listing: Listing, kind: str) -> list[ListingMedia]:
    return list(listing.media.ready().filter(kind=kind).order_by("position", "pk"))


def warnings(listing: Listing, shown: list[ListingMedia], board: list[ListingMedia]) -> list:
    """What the reviewer should look at first, most important first, as codes and numbers
    (copy deck review.warn.*, error.*, quality.*). Signals for a person, never proof."""
    found: list[dict] = []
    confirmed = listing.last_confirmed_at
    if confirmed is None or timezone.now() - confirmed > CONFIRMATION_VALID:
        days = (timezone.now() - confirmed).days if confirmed else None
        found.append({"code": "old_answer", "days": days})
    missing = lifecycle.missing_for_submit(listing)
    if missing:
        found.append({"code": "incomplete", "missing": missing})
    # The same number is "the owner" of other homes too: maybe a broker posing as an owner.
    others = other_homes_as_owner(listing)
    if others:
        found.append({"code": "same_number", "homes": others})
    pictures = [*shown, *board]
    if any(pipeline.similar_media(item).exists() for item in pictures):
        found.append({"code": "same_photo"})
    distances = [d for d in map(pipeline.capture_distance_m, pictures) if d is not None]
    if distances and max(distances) > FAR_PHOTO_M:
        found.append({"code": "far_photo", "metres": round(max(distances))})
    home = listing.home
    if possible_duplicate_homes(home).exists():
        found.append({"code": "same_place", "bhk": home.bhk})
    pin = pin_check(listing)
    if pin and not pin["inside"]:
        found.append({"code": "pin_outside", "area": pin["area"]})
    for item in shown:
        if item.kind == MediaKind.PHOTO:
            for flag in item.quality_flags:
                found.append({"code": "quality", "flag": flag, "room": item.room})
    # Why the automatic checks sent a posted home to a person (ADR-0011 D-64).
    post = Post.objects.filter(listing=listing).first()
    for problem in post.problems if post else []:
        found.append({"code": "posted", "problem": problem})
    return found


def pin_check(listing: Listing) -> dict | None:
    """Is the map pin inside the home's area? The staff forms' own rule (50 m tolerance,
    apps/geo/localities.py). None when the pin or the area's shape is not known."""
    home = listing.home
    if home.location is None or home.locality.boundary is None:
        return None
    return {"inside": pin_problem(home) is None, "area": home.locality.name}


def _photo_json(item: ListingMedia) -> dict:
    links = pipeline.view_urls(item)
    return {
        "id": item.public_id,
        "kind": item.kind,
        "room": item.room,
        "room_number": item.room_number,
        "thumb": links.get("thumb"),
        "display": links.get("display"),
        "clip": links.get("clip"),
        "seconds": round(item.duration_seconds) if item.duration_seconds else None,
    }


def _local_days(moment) -> int | None:
    if moment is None:
        return None
    return (timezone.localdate() - timezone.localdate(moment)).days


def _ordered(reasons: list[str], order: tuple[str, ...]) -> list[str]:
    return [reason for reason in order if reason in reasons]


def can(listing: Listing, user: User) -> dict:
    """The buttons this reviewer may press on this home (the lifecycle checks again)."""
    waiting_ = listing.publication_state in WAITING_STATES
    open_ = listing.publication_state in lifecycle.OPEN_STATES
    reviews = waiting_ and user.has_perm(lifecycle.staff_permission("approve"))
    return {
        "approve": reviews,
        "send_back": _ordered(allowed_reasons("request_correction", user), CORRECTION_ORDER)
        if reviews
        else [],
        "reject": _ordered(allowed_reasons("reject", user), REJECT_ORDER) if reviews else [],
        "still_free": open_ and user.has_perm(lifecycle.staff_permission("confirm_availability")),
        "rented": open_ and user.has_perm(lifecycle.staff_permission("mark_rented")),
        "remove": _ordered(allowed_reasons("remove", user), REMOVE_ORDER) if open_ else [],
        "check": open_ and user.has_perm(verification.PERMISSION),
        "call": listing.lister_id is not None and user.has_perm("listings.view_lister_phone"),
    }


def home_json(listing: Listing, user: User) -> dict:
    """One home for the review screen: codes and values, links to the copies seekers will see,
    and only the ids of the board photo and the voice notes (opened through logged calls)."""
    home = listing.home
    shown = _shown(listing)
    board = _team_only(listing, MediaKind.BOARD_PHOTO)
    voices = _team_only(listing, MediaKind.VOICE_NOTE)
    state = listing.availability_state
    when = listing.available_from if state == AvailabilityState.AVAILABLE_FROM else None
    when = listing.occupied_until if state == AvailabilityState.OCCUPIED_UNTIL else when
    posted = _posted_by([listing]).get(listing.pk, "")
    return {
        "id": listing.public_id,
        "state": listing.publication_state,
        "position": position(listing),
        "area": home.locality.name,
        "home": {name: getattr(home, name) for name in HOME_FIELDS},
        "listing": {name: _plain(getattr(listing, name)) for name in LISTING_FIELDS},
        "availability": {"state": state, "date": _plain(when)},
        "confirmed": {
            "source": listing.last_confirmed_source,
            "days": _local_days(listing.last_confirmed_at),
        },
        "posted": posted,
        "added_by": "" if posted else _staff_name(listing.created_by),
        "pin": pin_check(listing),
        "warnings": warnings(listing, shown, board),
        "photos": [_photo_json(item) for item in shown],
        "board": {"id": board[0].public_id} if board else None,
        "voice_notes": [
            {"id": item.public_id, "seconds": max(1, round(item.duration_seconds or 0))}
            for item in voices
        ],
        "note": listing.field_note,
        "can": can(listing, user),
    }


def _plain(value):
    return value.isoformat() if isinstance(value, date) else value


# --- Decisions (F5-02 ... F5-08) ---------------------------------------------------------------


def _take(listing: Listing, by: User) -> None:
    """A decision on a home nobody opened yet starts its review first (one more audit row)."""
    if listing.publication_state == PublicationState.SUBMITTED:
        lifecycle.start_review(listing, by=by)


def approve(listing: Listing, *, by: User) -> Listing:
    """Show to seekers (F5-02's main button)."""
    _take(listing, by)
    return lifecycle.approve(listing, by=by)


def send_back(
    listing: Listing, *, by: User, reason: str, note: str = "", voice: str = ""
) -> Listing:
    """Send back to fix (F5-04): the teammate sees the reason and the typed note on the phone,
    and can play the spoken note (`voice`: the id of a reviewer's note this reviewer recorded
    for this home and finished sending, P3-I17)."""
    voice_note = _own_review_note(listing, voice, by) if voice else None
    _take(listing, by)
    return lifecycle.request_correction(
        listing,
        by=by,
        reason=reason,
        note=note,
        voice_note=voice_note.public_id if voice_note else "",
    )


def _own_review_note(listing: Listing, voice: str, by: User) -> ListingMedia:
    note = (
        listing.media.filter(public_id=voice, kind=MediaKind.REVIEW_NOTE, uploaded_by=by)
        .exclude(status__in=(MediaStatus.AWAITING_UPLOAD, MediaStatus.FAILED))
        .first()
    )
    if note is None:
        raise ReviewError(
            "The spoken note did not reach us. Record it again, or type the note.",
            code="voice_note_missing",
            status=400,
        )
    return note


def reject(listing: Listing, *, by: User, reason: str, note: str = "") -> Listing:
    """Reject (F5-05): final, like every closed state (D-30)."""
    _take(listing, by)
    return lifecycle.reject(listing, by=by, reason=reason, note=note)


def still_free(listing: Listing, *, by: User) -> Listing:
    """The reviewer called the owner, who said it is still free (after F5-08). Recorded as our
    team's call with the same answer as before; a date that has passed means "free now"."""
    today = timezone.localdate()
    state, available_from, occupied_until = AvailabilityState.AVAILABLE_NOW, None, None
    if (
        listing.availability_state == AvailabilityState.AVAILABLE_FROM
        and listing.available_from
        and listing.available_from > today
    ):
        state, available_from = AvailabilityState.AVAILABLE_FROM, listing.available_from
    elif (
        listing.availability_state == AvailabilityState.OCCUPIED_UNTIL
        and listing.occupied_until
        and listing.occupied_until >= today
    ):
        state, occupied_until = AvailabilityState.OCCUPIED_UNTIL, listing.occupied_until
    return lifecycle.confirm_availability(
        listing,
        by=by,
        source=ConfirmationSource.OPS_CALL,
        state=state,
        available_from=available_from,
        occupied_until=occupied_until,
    )


def mark_rented(listing: Listing, *, by: User) -> Listing:
    """The owner told our team it is rented (F5-07): the listing closes."""
    return lifecycle.mark_rented(listing, by=by, source=ConfirmationSource.OPS_CALL)


def remove(listing: Listing, *, by: User, reason: str, note: str = "") -> Listing:
    return lifecycle.remove(listing, by=by, reason=reason, note=note)


def record_check(
    listing: Listing, *, by: User, level: str, result: str, document_type: str = ""
) -> None:
    """Record a check (F5-07): the evidence ladder, append-only (apps/ops/verification.py)."""
    verification.record(
        listing, by=by, level=level, result=result, document_type=document_type or ""
    )


CHECK_RESULTS = tuple(VerificationResult.values)
DOCUMENT_TYPES = tuple(DocumentType.values)


# --- Logged views: the owner's number, the board photo, the voice note ---------------------------


def owner_phone(listing: Listing, *, by: User) -> str:
    """The owner's number for "Call the owner" (F5-07, F5-08): an audited "Show" like the back
    office's (ADR-0006): who and when, never the number itself."""
    lister = listing.lister
    if lister is None:
        raise ReviewError("This home has no owner's number.", code="no_lister", status=409)
    if not by.has_perm("listings.view_lister_phone"):
        audit.record(
            actor=by, action="pii.view_refused", target=lister, changes={"fields": ["phone"]}
        )
        raise ReviewError("Your staff role can't see phone numbers.", code="no_role", status=403)
    audit.record(
        actor=by,
        action="pii.view",
        target=lister,
        changes={"fields": ["phone"], "listing": listing.public_id},
    )
    return lister.phone


def open_media(listing: Listing, media_id: str, what: str, *, by: User) -> str:
    """A short-lived link to the board photo ("board") or a voice note ("voice"), logged by the
    back office's own code (apps/ops/console.py)."""
    media = ListingMedia.objects.ready().filter(listing=listing, public_id=media_id).first()
    if media is None or what not in ("board", "voice"):
        raise ReviewError("No such file.", code="not_found", status=404)
    try:
        return open_private_media(by, listing, media, what)
    except Http404:
        raise ReviewError("No such file.", code="not_found", status=404) from None
    except PermissionDenied:
        raise ReviewError("Your staff role can't open it.", code="no_role", status=403) from None
