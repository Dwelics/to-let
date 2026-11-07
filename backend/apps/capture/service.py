"""Field capture: the team's drafts from To-Let boards (ADR-0007, task P3-I13).

The phone app keeps a draft on the phone until it has a pin, a size and a type. Then it sends
the latest answers here, as often as it likes: the same answers twice change nothing.
Everything that leaves a record (an owner's permission, an availability answer, Send) is its
own call, and each one is safe to repeat. States still change only in
apps/listings/lifecycle.py.
"""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from django.contrib.gis.geos import Point
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core import audit
from apps.core.phone import mask_phone
from apps.geo.localities import locality_for_point
from apps.listings import lifecycle
from apps.listings.models import (
    AvailabilityEvent,
    AvailabilityEventKind,
    ConfirmationSource,
    Home,
    Lister,
    Listing,
    ListingType,
    PublicationState,
    Source,
)
from apps.media import pipeline
from apps.media.models import VOICE_KINDS, ListingMedia, MediaKind, MediaStatus
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

# The phone may change a draft only before Send, or after a reviewer sent it back.
EDITABLE_STATES = frozenset({PublicationState.DRAFT, PublicationState.NEEDS_CORRECTION})
SENT_STATES = frozenset({PublicationState.SUBMITTED, PublicationState.IN_REVIEW})
# What a home reopened on the phone lists from our side (P3-I18): the teammate's own captures.
# Not the reviewer's spoken note (it plays through fix_voice_url), not unfinished or failed files.
PHONE_MEDIA_KINDS = (
    MediaKind.PHOTO,
    MediaKind.CLIP,
    MediaKind.BOARD_PHOTO,
    MediaKind.VOICE_NOTE,
)
PHONE_MEDIA_STATES = (MediaStatus.UPLOADED, MediaStatus.PROCESSING, MediaStatus.READY)
# The phone's browser must not keep these files after the screen closes: the board photo shows
# the owner's number, and the phone forgets a home's photos once it is sent (ADR-0007 §5a).
PHONE_LINK_CACHE = "private, no-store"
# The permissions read aloud on the capture call (F1-15, F1-16; D-26, D-37).
CAPTURE_PURPOSES = (
    ConsentPurpose.CONTACT_CALL,
    ConsentPurpose.CONTACT_WHATSAPP,
    ConsentPurpose.OWNER_UPDATES,
    ConsentPurpose.MEDIA_CAPTURE,
)
# Which wording was read to the owner: the consent.* sentences of copy deck v1.
CONSENT_TEXT_VERSION = "copy-deck-v1"

HOME_FIELDS = (
    "bhk",
    "home_type",
    "floor_number",
    "water_sources",
    "has_bike_parking",
    "has_car_parking",
)
LISTING_FIELDS = (
    "listing_type",
    "rent_amount",
    "deposit_amount",
    "lease_amount",
    "lease_term_months",
    "maintenance_amount",
    "brokerage_amount",
    "painting_charge_amount",
    "notice_period_months",
    "lock_in_months",
    "tenant_types",
    "food_preference",
    "pets_allowed",
    "max_occupants",
    "viewing_keys_with",
    "viewing_hours_note",
    "viewing_times",
    "board_spotted_on",
    "field_note",
)
LEASE_ONLY = ("lease_amount", "lease_term_months")  # a rent listing has no lease amount (DB rule)
# The audit notes that these changed, never what they say: the exact pin (ADR-0005) and our
# teammate's free-text note (it may name people).
AUDIT_MARKERS = {"home.location": "pin", "listing.field_note": "note"}


class CaptureError(Exception):
    """A capture call can't be done. Nothing was changed. `fields` = {"listing.rent_amount":
    "min_value"} for answers that are not right."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        status: int = 400,
        fields: dict[str, str] | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.fields = fields or {}


def _invalid(fields: dict[str, str]) -> CaptureError:
    return CaptureError("Some answers are not right.", code="invalid", fields=fields)


# --- Drafts ----------------------------------------------------------------------------------


def find(client_ref: UUID, *, by: User) -> Listing:
    """The draft with this reference, if `by` captured it. A draft belongs to the teammate who
    captured it: another teammate's draft answers "No such draft", the same as one that doesn't
    exist (P3-T01, object-level authorization)."""
    listing = (
        Listing.objects.select_related("home__locality", "lister")
        .filter(client_ref=client_ref, created_by=by)
        .first()
    )
    if listing is None:
        raise _no_such_draft()
    return listing


def _no_such_draft() -> CaptureError:
    return CaptureError("No such draft.", code="not_found", status=404)


def save_draft(client_ref: UUID, data: dict, *, by: User) -> tuple[Listing, bool]:
    """Create the draft (it needs a pin, a size and a type) or change its answers.
    Returns (listing, created). Answers not sent stay as they are; null = "Ask owner"."""
    with transaction.atomic():
        listing = (
            Listing.objects.select_for_update(of=("self",))
            .select_related("home", "lister")
            .filter(client_ref=client_ref)
            .first()
        )
        created = listing is None
        if not created and listing.created_by_id != by.pk:
            raise _no_such_draft()  # another teammate's draft (see find)
        if created:
            _require_basics(data)
            home = Home(home_type=data["home"]["home_type"], bhk=data["home"]["bhk"])
            listing = Listing(
                home=home,
                client_ref=client_ref,
                source=Source.TO_LET_BOARD,
                board_spotted_on=timezone.localdate(),
                created_by=by,
            )
            before: dict = {}
        elif listing.publication_state not in EDITABLE_STATES:
            raise CaptureError(
                "This home was sent already; a reviewer must send it back first.",
                code="not_editable",
                status=409,
            )
        else:
            before = _snapshot(listing)
        _apply(listing, data, by=by)
        changes = _changes(before, _snapshot(listing))
        if created or changes:
            action = "capture.create" if created else "capture.update"
            audit.record(actor=by, action=action, target=listing, changes=changes)
    return listing, created


def _require_basics(data: dict) -> None:
    missing = {}
    if "location" not in data:
        missing["location"] = "required"
    for name in ("bhk", "home_type"):
        if name not in data.get("home", {}):
            missing[f"home.{name}"] = "required"
    if missing:
        raise _invalid(missing)


def _apply(listing: Listing, data: dict, *, by: User) -> None:
    home = listing.home
    if "location" in data:
        _set_location(home, data["location"])
    for name in HOME_FIELDS:
        if name in data.get("home", {}):
            setattr(home, name, data["home"][name])
    home.save()
    listing.home = home
    if "lister" in data:
        _set_lister(listing, data["lister"], by=by)
    _set_listing_fields(listing, data.get("listing", {}))
    listing.save()


def _set_location(home: Home, location: dict) -> None:
    point = Point(location["lng"], location["lat"], srid=4326)
    locality = locality_for_point(point)
    if locality is None:
        raise CaptureError(
            "This place is outside the areas we cover.", code="out_of_area", status=400
        )
    home.location = point
    home.locality = locality


def _set_lister(listing: Listing, values: dict, *, by: User) -> None:
    """One owner number = one lister (D-28): a number we know finds that person again."""
    if "phone" in values:
        # get_or_create: two phones capturing the same owner at once still make one lister.
        lister, _ = Lister.objects.get_or_create(
            phone_hash=Lister.hash_for(values["phone"]),
            defaults={"phone": values["phone"], "created_by": by},
        )
        if values.get("name") and not lister.display_name:
            lister.display_name = values["name"]
        if "preferred_language" in values:
            lister.preferred_language = values["preferred_language"]
        lister.save()
        listing.lister = lister
    elif listing.lister_id is None:
        raise _invalid({"lister.phone": "required"})
    if "role" in values:
        listing.lister_role = values["role"]


def _set_listing_fields(listing: Listing, values: dict) -> None:
    listing_type = values.get("listing_type", listing.listing_type)
    if listing_type == ListingType.LEASE and values.get("deposit_amount") is not None:
        raise _invalid({"listing.deposit_amount": "not_for_lease"})
    if listing_type == ListingType.RENT:
        wrong = {f"listing.{name}": "not_for_rent" for name in LEASE_ONLY if values.get(name)}
        if wrong:
            raise _invalid(wrong)
    for name in LISTING_FIELDS:
        if name in values:
            setattr(listing, name, values[name])
    # Switching rent <-> lease drops what the other type can't have (DB rules, D-28).
    if listing_type == ListingType.LEASE:
        listing.deposit_amount = None
    else:
        listing.lease_amount = None
        listing.lease_term_months = None


def _snapshot(listing: Listing) -> dict:
    """The capture answers, for the audit. Sensitive values (the phone, the exact pin) are
    never written: the lister appears by id, the pin only as a marker."""
    home = listing.home
    values: dict = {f"home.{name}": getattr(home, name) for name in HOME_FIELDS}
    values["home.locality"] = home.locality_id
    values["home.location"] = home.location.coords if home.location else None
    values["lister"] = listing.lister_id
    values["listing.lister_role"] = listing.lister_role
    values.update({f"listing.{name}": getattr(listing, name) for name in LISTING_FIELDS})
    return values


def _changes(before: dict, after: dict) -> dict:
    changes = {}
    for key, value in after.items():
        old = before.get(key)
        if old == value:
            continue
        if key in AUDIT_MARKERS:  # e.g. a moved pin is noted, its place never (ADR-0005)
            marker = AUDIT_MARKERS[key]
            changes[key] = [marker if old else None, marker if value else None]
            continue
        changes[key] = [_plain(old), _plain(value)]
    return changes


def _plain(value):
    return value.isoformat() if isinstance(value, date) else value


# --- Things that leave a record: each call is safe to repeat --------------------------------


def record_consent(
    listing: Listing, *, purpose: str, granted: bool, by: User, when: datetime | None = None
) -> bool:
    """The owner's spoken Yes or No to one permission (method verbal_phone, D-26). A "No"
    withdraws an earlier "Yes" (kept as proof). Returns whether anything changed."""
    if listing.lister_id is None:
        raise CaptureError("Add the owner's number first.", code="no_lister", status=409)
    when = when or timezone.now()
    with transaction.atomic():
        Listing.objects.select_for_update(of=("self",)).filter(pk=listing.pk).first()
        active = ConsentRecord.objects.active().filter(
            lister_id=listing.lister_id, listing=listing, purpose=purpose
        )
        if granted:
            if active.exists():
                return False
            ConsentRecord.objects.create(
                lister_id=listing.lister_id,
                listing=listing,
                purpose=purpose,
                method=ConsentMethod.VERBAL_PHONE,
                notice_version=CONSENT_TEXT_VERSION,
                granted_at=when,
                recorded_by=by,
            )
        else:
            withdrawn = list(active)
            if not withdrawn:
                return False
            for record in withdrawn:
                record.withdraw(max(when, record.granted_at))
        audit.record(
            actor=by,
            action="capture.consent",
            target=listing,
            changes={purpose: [not granted, granted]},
        )
    return True


def confirm_from_call(
    listing: Listing,
    *,
    by: User,
    state: str,
    available_from: date | None,
    occupied_until: date | None,
    occurred_at: datetime,
) -> Listing:
    """What the owner said on the call about when the home is free. The same answer sent
    again (same call time) is recorded once."""
    already = AvailabilityEvent.objects.filter(
        listing=listing,
        kind=AvailabilityEventKind.CONFIRMED,
        source=ConfirmationSource.OWNER_CALL,
        occurred_at=occurred_at,
        availability_state=state,
    ).exists()
    if already:
        return listing
    return lifecycle.confirm_availability(
        listing,
        by=by,
        source=ConfirmationSource.OWNER_CALL,
        state=state,
        available_from=available_from,
        occupied_until=occupied_until,
        occurred_at=occurred_at,
    )


def send(listing: Listing, *, by: User) -> Listing:
    """Send the draft to review (lifecycle.submit). Sending twice is fine."""
    if listing.publication_state in SENT_STATES:
        return listing
    return lifecycle.submit(listing, by=by)


# --- What the phone gets back ----------------------------------------------------------------


def my_drafts(user: User, *, limit: int = 50) -> list[Listing]:
    return list(
        Listing.objects.select_related("home__locality", "lister")
        .filter(created_by=user, client_ref__isnull=False)
        .order_by("-updated_at")[:limit]
    )


def fix_note(listing: Listing) -> dict | None:
    """What the reviewer asked to fix, for a home sent back (P3-I16): the reason code, the
    reviewer's own words from that Send back (the audit row of `request_correction`) and
    whether they also spoke a note (P3-I17; it plays through fix_voice_url). Nothing else from
    the audit leaves the server. None for any other state."""
    if listing.publication_state != PublicationState.NEEDS_CORRECTION:
        return None
    row = _last_send_back(listing)
    return {
        "reason": listing.state_reason,
        "note": row.note if row else "",
        "voice": _spoken_note(listing, row) is not None,
    }


def fix_voice_url(listing: Listing, *, by: User) -> str:
    """A short-lived link to the reviewer's spoken note of the last Send back, for the teammate
    who captured the home (the caller found the draft with `find(..., by=)`). The field team
    has no private-media permission: this narrow rule opens only this note, of their own home,
    while it waits for their fix, and every listen is logged (P3-I17)."""
    note = None
    if listing.publication_state == PublicationState.NEEDS_CORRECTION:
        note = _spoken_note(listing, _last_send_back(listing))
    if note is None:
        raise CaptureError("There is no spoken note for this home.", code="not_found", status=404)
    link = pipeline.view_urls(note).get("voice")
    if not link:
        raise CaptureError(
            "The spoken note is not ready yet. Try again in a minute.",
            code="voice_not_ready",
            status=409,
        )
    audit.record(
        actor=by,
        action="media.view_review_note",
        target=note,
        changes={"listing": listing.public_id},
    )
    return link


def phone_media(listing: Listing) -> list[dict]:
    """The home's photos, videos, board photo and our teammate's voice note, for the phone to
    list when the home is reopened from our side (P3-I18: after a Send back, or on a new phone).
    Codes only: the pictures themselves come through media_links, each one logged."""
    if listing.publication_state not in EDITABLE_STATES:
        return []
    items = listing.media.filter(kind__in=PHONE_MEDIA_KINDS, status__in=PHONE_MEDIA_STATES)
    return [
        {
            "id": media.public_id,
            "kind": media.kind,
            "room": media.room,
            "room_number": media.room_number,
            "status": media.status,
            "duration_seconds": media.duration_seconds,
        }
        for media in items.order_by("position", "pk")
    ]


def media_links(listing: Listing, wanted: list[str], *, by: User) -> dict[str, str]:
    """Short-lived links to what the phone shows of the teammate's own home while it can still
    be changed (the caller found it with `find(..., by=)`): the small picture of a photo, a
    video or the board photo, and the sound of the teammate's voice note. Never an original or
    a big copy. The field team has no private-media permission: this narrow rule covers only
    their own home, and every link is logged (`media.view_own_capture`, P3-I18). Items not
    ready yet, not this home's or not the phone's kinds get no link."""
    if listing.publication_state not in EDITABLE_STATES:
        raise CaptureError(
            "This home was sent already; a reviewer must send it back first.",
            code="not_editable",
            status=409,
        )
    items = listing.media.filter(
        public_id__in=set(wanted), kind__in=PHONE_MEDIA_KINDS, status=MediaStatus.READY
    ).order_by("position", "pk")
    links: dict[str, str] = {}
    with transaction.atomic():  # every link given is logged, or none is given
        for media in items:
            copy = "voice" if media.kind in VOICE_KINDS else "thumb"
            link = pipeline.view_url(media, copy, cache_control=PHONE_LINK_CACHE)
            if not link:
                continue
            audit.record(
                actor=by,
                action="media.view_own_capture",
                target=media,
                changes={"listing": listing.public_id, "copy": copy},
            )
            links[media.public_id] = link
    return links


def _last_send_back(listing: Listing):
    return (
        audit.history_for(listing)
        .filter(action="listing.request_correction")
        .order_by("-created_at", "-pk")
        .first()
    )


def _spoken_note(listing: Listing, row) -> ListingMedia | None:
    voice = (row.changes or {}).get("voice_note") if row else None
    if not voice:
        return None
    return (
        listing.media.filter(public_id=voice, kind=MediaKind.REVIEW_NOTE)
        .exclude(status=MediaStatus.FAILED)
        .first()
    )


def draft_json(listing: Listing) -> dict:
    """A draft for the phone: codes and values, never the full number or the exact pin."""
    home = listing.home
    lister = listing.lister
    active = set(
        ConsentRecord.objects.active()
        .filter(lister_id=listing.lister_id, listing=listing, purpose__in=CAPTURE_PURPOSES)
        .values_list("purpose", flat=True)
    )
    return {
        "client_ref": str(listing.client_ref),
        "public_id": listing.public_id,
        "publication_state": listing.publication_state,
        "state_reason": listing.state_reason,
        "availability_state": listing.availability_state,
        "available_from": _plain(listing.available_from),
        "occupied_until": _plain(listing.occupied_until),
        "location_set": home.location is not None,
        "locality": {"slug": home.locality.slug, "name": home.locality.name},
        "home": {name: getattr(home, name) for name in HOME_FIELDS},
        "lister": None
        if lister is None
        else {
            "phone": mask_phone(lister.phone),
            "name": lister.display_name,
            "preferred_language": lister.preferred_language,
            "role": listing.lister_role,
        },
        "listing": {name: _plain(getattr(listing, name)) for name in LISTING_FIELDS},
        "consents": {purpose: purpose in active for purpose in CAPTURE_PURPOSES},
        "missing": lifecycle.missing_for_submit(listing),
        "media": phone_media(listing),
        "fix": fix_note(listing),
        "editable": listing.publication_state in EDITABLE_STATES,
        "updated_at": listing.updated_at.isoformat(),
    }
