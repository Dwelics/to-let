"""Putting a home on To-Let from the website (ADR-0011).

Who posts (D-61):
- the owner, for their own home: the number they signed in with is the owner's number, their
  own video and photos are shown as soon as the home is shown, and their own taps give the
  permissions (to show the number, the weekly "still free?");
- a tenant moving out, or a neighbour who saw a To-Let board: they record the home and type the
  owner's number. The home waits for the owner's own yes from that number (D-62), and is
  closed if the owner says it is not free, says it is not theirs, or never answers.

Every post is tied to a person who signed in with the phone code (D-65). When it is complete,
`advance` sends it on: the photos are cut from the video, the lifecycle's submit, then the
automatic checks (apps/posting/checks.py): nothing wrong -> shown at once by the system; a
problem -> a person checks it, with the reasons (D-64). A shared home that goes live gives its
poster extra owner numbers (D-66); a fake one gives strikes, and enough strikes stop the
person from posting.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.contrib.gis.geos import Point
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import User
from apps.core import audit
from apps.core.phone import normalize_indian_phone
from apps.core.words import t
from apps.geo.localities import locality_for_point
from apps.listings import lifecycle
from apps.listings.models import (
    AvailabilityState,
    Bhk,
    ConfirmationSource,
    Furnishing,
    Home,
    HomeType,
    Lister,
    ListerRole,
    Listing,
    ListingType,
    Locality,
    PublicationState,
    Source,
    StateReason,
    TenantType,
)
from apps.media.models import MediaKind, MediaStatus
from apps.outbox import messages
from apps.outbox.models import Channel, OutboxMessage
from apps.outbox.service import enqueue
from apps.posting.models import (
    BLOCKED_AT,
    CHECKED_AT,
    AnswerVia,
    Contributor,
    OwnerAnswer,
    Post,
    Relation,
    Standing,
    new_code,
)
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

logger = logging.getLogger(__name__)

# --- Numbers [E] (ADR-0011) -----------------------------------------------------------------
MAX_OPEN_POSTS = 3  # not yet shown or closed, per person
MAX_POSTS_PER_DAY = 5
OWNER_ANSWER_WITHIN = timedelta(days=7)  # then a shared home is closed (no strike)
REMIND_AFTER = timedelta(days=2)  # one reminder on WhatsApp
REWARD_NUMBERS = 3  # extra owner numbers for a shared home that goes live
MAX_AMOUNT = 10_000_000  # ₹1 crore: anything above is a typing slip
MAX_SALE_AMOUNT = 1_00_00_00_000  # ₹100 crore: a price for sale above it is a typing slip (D-68)
MAX_ADDRESS = 300  # the typed address (Home.address keeps up to 300 characters)
NOTICE = "posting-v1"  # the words the person agreed to on the post pages (copy deck §20)

SHOWN_STATES = (PublicationState.PUBLISHED,)
OPEN_POST_STATES = (
    PublicationState.DRAFT,
    PublicationState.SUBMITTED,
    PublicationState.IN_REVIEW,
    PublicationState.NEEDS_CORRECTION,
)


class PostError(Exception):
    """A post can't go on; `code` names the copy deck's words (post.error.<code>)."""

    def __init__(self, code: str, *, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


# --- Who may post ------------------------------------------------------------------------------


def contributor(user: User) -> Contributor:
    found, _ = Contributor.objects.get_or_create(
        user=user, defaults={"phone_hash": user.phone_hash or ""}
    )
    return found


def is_blocked(user: User) -> bool:
    """Blocked as this account, or as an earlier account with the same number (D-65)."""
    if Contributor.objects.filter(user=user, standing=Standing.BLOCKED).exists():
        return True
    return bool(user.phone_hash) and (
        Contributor.objects.filter(phone_hash=user.phone_hash, standing=Standing.BLOCKED).exists()
    )


def why_not(user: User | None) -> str | None:
    """Why this person can't start a new post now (post.error.<code>), or None."""
    if user is None or not user.is_authenticated:
        return "sign_in"
    if user.is_staff:
        return "staff"
    if is_blocked(user):
        return "blocked"
    posts = Post.objects.filter(poster=user)
    if posts.filter(listing__publication_state__in=OPEN_POST_STATES).count() >= MAX_OPEN_POSTS:
        return "too_many_open"
    since = timezone.now() - timedelta(days=1)
    if posts.filter(created_at__gte=since).count() >= MAX_POSTS_PER_DAY:
        return "too_many_today"
    return None


# --- Start: the home's basics ---------------------------------------------------------------------


@dataclass(frozen=True)
class Basics:
    relation: str
    home_type: str
    bhk: str
    listing_type: str
    amount: int  # the rent a month, or the lease amount
    deposit: int | None = None
    maintenance: int | None = None
    furnishing: str = ""
    tenant_types: tuple[str, ...] = ()
    available_from: date | None = None  # None = free now
    lat: float | None = None  # the phone's place (at the home)
    lng: float | None = None
    area: str = ""  # or the area chosen from the list (its slug)
    address: str = ""  # house number and street, typed (D-68): encrypted, only staff see it
    pincode: str = ""  # the home's PIN code, typed (D-69: any place in India); else the area's


def check_basics(basics: Basics) -> dict[str, str]:
    """{field: code} for what is wrong (post.error.<code>); empty = fine."""
    wrong: dict[str, str] = {}
    if basics.relation not in Relation.values:
        wrong["relation"] = "choose"
    if basics.home_type not in HomeType.values:
        wrong["home_type"] = "choose"
    if basics.bhk not in Bhk.values:
        wrong["bhk"] = "choose"
    if basics.listing_type not in ListingType.values:
        wrong["listing_type"] = "choose"
    biggest = MAX_SALE_AMOUNT if basics.listing_type == ListingType.SALE else MAX_AMOUNT
    if not 0 < basics.amount <= biggest:
        wrong["amount"] = "amount"
    for name in ("deposit", "maintenance"):
        value = getattr(basics, name)
        if value is not None and not 0 <= value <= MAX_AMOUNT:
            wrong[name] = "amount"
    if basics.furnishing and basics.furnishing not in Furnishing.values:
        wrong["furnishing"] = "choose"
    if any(kind not in TenantType.values for kind in basics.tenant_types):
        wrong["tenant_types"] = "choose"
    if basics.available_from and basics.available_from < timezone.localdate():
        wrong["available_from"] = "date_past"
    if (basics.lat is None or basics.lng is None) and not basics.area:
        wrong["place"] = "place"
    if len(basics.address) > MAX_ADDRESS:
        wrong["address"] = "address"
    if basics.pincode and not (
        len(basics.pincode) == 6 and basics.pincode.isdigit() and basics.pincode[0] in "12345678"
    ):
        wrong["pincode"] = "pincode"
    return wrong


def _place(basics: Basics) -> tuple[Point, Locality]:
    if basics.lat is not None and basics.lng is not None:
        point = Point(basics.lng, basics.lat, srid=4326)
        locality = locality_for_point(point)
        if locality is None:
            raise PostError("out_of_area")
        return point, locality
    locality = Locality.objects.filter(slug=basics.area, is_active=True).first()
    centre = locality.centre() if locality is not None else None
    if centre is None:
        raise PostError("out_of_area")
    # Seekers only ever see the area (ADR-0005); without the phone's place, the area's point
    # (Bengaluru's areas, D-68) or a point inside its drawn shape.
    return Point(centre.x, centre.y, srid=4326), locality


def start(user: User, basics: Basics) -> Post:
    """A new draft home for this person, from the basics. Owner: the lister is them."""
    problem = why_not(user)
    if problem:
        raise PostError(problem, status=403)
    wrong = check_basics(basics)
    if wrong:
        raise PostError(next(iter(wrong.values())))
    point, locality = _place(basics)
    lease = basics.listing_type == ListingType.LEASE
    sale = basics.listing_type == ListingType.SALE
    with transaction.atomic():
        home = Home.objects.create(
            locality=locality,
            location=point,
            home_type=basics.home_type,
            bhk=basics.bhk,
            address=basics.address.strip() or None,
            pincode=basics.pincode or locality.pincode,
        )
        lister = _owner_lister(user) if basics.relation == Relation.OWNER else None
        listing = Listing.objects.create(
            home=home,
            lister=lister,
            lister_role=ListerRole.OWNER,
            source=Source.OWNER_SELF if basics.relation == Relation.OWNER else Source.SHARED,
            created_by=user,
            listing_type=basics.listing_type,
            rent_amount=None if lease or sale else basics.amount,
            lease_amount=basics.amount if lease else None,
            sale_amount=basics.amount if sale else None,
            deposit_amount=None if lease or sale else basics.deposit,
            maintenance_amount=basics.maintenance,
            furnishing=basics.furnishing,
            # None = not said (the database refuses an empty list); each kind once.
            tenant_types=list(dict.fromkeys(basics.tenant_types)) or None,
            available_from=basics.available_from,
            board_spotted_on=(
                timezone.localdate() if basics.relation == Relation.NEIGHBOUR else None
            ),
        )
        post = Post.objects.create(
            listing=listing,
            poster=user,
            relation=basics.relation,
            place_by_phone=basics.lat is not None,
        )
        audit.record(
            actor=user,
            action="posting.start",
            target=listing,
            changes={"relation": basics.relation, "place_by_phone": post.place_by_phone},
        )
    contributor(user)
    return post


def update_basics(post: Post, basics: Basics) -> None:
    """The poster changes the basics before Send (the review on the last step, D-68). After
    Send the home is checked and shown as it was sent: a change then is a new post."""
    post.refresh_from_db()  # Send may have happened in another request
    if post.sent_at is not None:
        raise PostError("already_sent", status=409)
    wrong = check_basics(basics)
    if wrong:
        raise PostError(next(iter(wrong.values())))
    point, locality = _place(basics)
    lease = basics.listing_type == ListingType.LEASE
    sale = basics.listing_type == ListingType.SALE
    listing = post.listing
    home = listing.home
    with transaction.atomic():
        home.locality = locality
        home.location = point
        home.home_type = basics.home_type
        home.bhk = basics.bhk
        home.address = basics.address.strip() or None
        home.pincode = basics.pincode or locality.pincode
        home.save()
        listing.listing_type = basics.listing_type
        listing.rent_amount = None if lease or sale else basics.amount
        listing.lease_amount = basics.amount if lease else None
        listing.sale_amount = basics.amount if sale else None
        listing.deposit_amount = None if lease or sale else basics.deposit
        listing.maintenance_amount = basics.maintenance
        listing.furnishing = basics.furnishing
        listing.tenant_types = list(dict.fromkeys(basics.tenant_types)) or None
        listing.available_from = basics.available_from
        listing.save()
        post.place_by_phone = basics.lat is not None
        post.save(update_fields=["place_by_phone"])
        audit.record(
            actor=post.poster,
            action="posting.change",
            target=listing,
            changes={"place_by_phone": post.place_by_phone},
        )


def _owner_lister(user: User) -> Lister:
    """One owner number = one lister (D-28): the owner's own account is linked to it."""
    lister, _ = Lister.objects.get_or_create(
        phone_hash=user.phone_hash, defaults={"phone": user.phone, "created_by": user}
    )
    if lister.user_id is None:
        lister.user = user
        lister.save(update_fields=["user", "updated_at"])
    return lister


# --- The owner's number (shared homes) ---------------------------------------------------------


def set_owner_number(post: Post, raw_phone: str, *, name: str = "") -> None:
    if not post.shared:
        raise PostError("not_shared", status=409)
    if post.sent_at is not None:
        raise PostError("already_sent", status=409)
    try:
        phone = normalize_indian_phone(raw_phone)
    except ValidationError:
        raise PostError("phone") from None
    phone_hash = Lister.hash_for(phone)
    if phone_hash == post.poster.phone_hash:
        raise PostError("own_number")
    with transaction.atomic():
        lister, _ = Lister.objects.get_or_create(
            phone_hash=phone_hash, defaults={"phone": phone, "created_by": post.poster}
        )
        name = name.strip()[:80]
        if name and not lister.display_name:
            lister.display_name = name
            lister.save(update_fields=["display_name", "updated_at"])
        listing = post.listing
        listing.lister = lister
        listing.save(update_fields=["lister", "updated_at"])
        audit.record(actor=post.poster, action="posting.owner_number", target=listing)


# --- Send ---------------------------------------------------------------------------------------


def what_is_missing(post: Post) -> list[str]:
    """What the post still needs before Send (post.missing.<code>)."""
    listing = post.listing
    media = listing.media.exclude(status=MediaStatus.FAILED)
    missing = []
    has_video = media.filter(kind=MediaKind.CLIP).exists()
    if not has_video and media.filter(kind=MediaKind.PHOTO).count() < 3:
        missing.append("video")
    if (
        post.relation == Relation.NEIGHBOUR
        and not media.filter(kind=MediaKind.BOARD_PHOTO).exists()
    ):
        missing.append("board")
    if post.shared and listing.lister_id is None:
        missing.append("owner_number")
    return missing


def send(
    post: Post,
    *,
    show_number: bool = True,
    whatsapp_chat: bool = False,
    weekly: bool = True,
    advance_now: bool = True,
) -> Post:
    """The poster taps Send. The owner: their own permissions, and "it's free" from the app.
    Shared: the owner gets the question on WhatsApp, with the code (D-62). `advance_now=False`
    leaves the photos and the checks to a background job (the website's Send, D-68: the page
    answers at once and shows the steps as they happen)."""
    missing = what_is_missing(post)
    if missing:
        raise PostError(f"missing_{missing[0]}", status=409)
    listing = post.listing
    now = timezone.now()
    with transaction.atomic():
        post = Post.objects.select_for_update().get(pk=post.pk)
        if post.sent_at is not None:
            return post
        if post.relation == Relation.OWNER:
            if not show_number:
                raise PostError("show_number", status=409)
            wanted = {
                ConsentPurpose.CONTACT_CALL: True,
                ConsentPurpose.CONTACT_WHATSAPP: whatsapp_chat,
                ConsentPurpose.OWNER_UPDATES: weekly,
            }
            for purpose, granted in wanted.items():
                if granted:
                    _consent(listing, purpose, ConsentMethod.IN_APP, by=post.poster, when=now)
        post.sent_at = now
        if post.shared:
            post.code = _unique_code()
            post.asked_at = now
        post.save()
        audit.record(actor=post.poster, action="posting.send", target=listing)
    if post.relation == Relation.OWNER:
        _owner_says_free(listing, post.poster, now)
    else:
        ask_owner(post)
    if advance_now:
        advance_safely(post)
    else:
        from apps.posting import tasks  # the jobs module imports this one

        post_id = post.pk
        transaction.on_commit(lambda: tasks.queue_advance(post_id))
    return post


def on_media_ready(sender, *, media, **kwargs) -> None:
    """media_ready (apps/media/signals.py): a sent post whose video was still being made moves
    on now, in a job of its own (D-68), not at the next minute."""
    from apps.posting import tasks  # the jobs module imports this one

    if media.kind != MediaKind.CLIP:
        return
    post = Post.objects.filter(
        listing_id=media.listing_id,
        sent_at__isnull=False,
        listing__publication_state=PublicationState.DRAFT,
    ).first()
    if post is not None:
        post_id = post.pk
        transaction.on_commit(lambda: tasks.queue_advance(post_id))


def _unique_code() -> str:
    for _ in range(20):
        code = new_code()
        if not Post.objects.filter(code=code).exists():
            return code
    raise PostError("try_again", status=503)  # 32^4 codes: practically never


def _owner_says_free(listing: Listing, owner: User, when: datetime) -> None:
    listing.refresh_from_db()
    free_from = listing.available_from
    later = free_from is not None and free_from > timezone.localdate()
    lifecycle.confirm_availability(
        listing,
        by=owner,
        source=ConfirmationSource.OWNER_APP,
        state=AvailabilityState.AVAILABLE_FROM if later else AvailabilityState.AVAILABLE_NOW,
        available_from=free_from if later else None,
        occurred_at=when,
    )


def _consent(listing: Listing, purpose: str, method: str, *, by: User | None, when) -> None:
    exists = (
        ConsentRecord.objects.active()
        .filter(lister_id=listing.lister_id, listing=listing, purpose=purpose)
        .exists()
    )
    if not exists:
        ConsentRecord.objects.create(
            lister_id=listing.lister_id,
            listing=listing,
            purpose=purpose,
            method=method,
            notice_version=NOTICE,
            granted_at=when,
            recorded_by=by,
        )


# --- Asking the owner (shared homes, D-62) -------------------------------------------------------


def ask_owner(post: Post, *, again: bool = False) -> bool:
    """Our WhatsApp question to the owner, with three buttons (queued; sent when WhatsApp is
    set up, shown on the demo phone in demo mode). The code works without it: the poster can
    also pass the question on from their own WhatsApp (share_text)."""
    listing = post.listing
    if not post.waiting_for_owner or listing.lister_id is None:
        return False
    template = messages.OWNER_SHARED_AGAIN if again else messages.OWNER_SHARED
    _message, created = enqueue(
        key=f"{template}:{post.pk}",
        channel=Channel.WHATSAPP,
        template=template,
        lister=listing.lister,
        params=_ask_params(post),
        listing=listing,
    )
    return created


def _ask_params(post: Post) -> dict:
    listing = post.listing
    lister = listing.lister
    lang = (lister.preferred_language if lister else "") or "en"
    return {
        "bhk": t(f"choice.bhk.{listing.home.bhk}", lang),
        "area": listing.home.locality.name,
        "code": post.code or "",
        "lang": lang,
    }


def still_waiting(message) -> str | None:
    """The outbox's check just before sending the owner's question: not if answered meanwhile."""
    post = Post.objects.filter(listing_id=message.listing_id).first()
    if post is None or not post.waiting_for_owner:
        return "answered"
    return None


def owner_said(
    post: Post, answer: str, *, via: str, by: User | None = None, at: datetime | None = None
) -> str:
    """The owner's answer about a shared home. Returns what happened (also the audit's
    action): "shown", "to_person", "waiting_media", "closed", "already" ..."""
    if answer not in OwnerAnswer.values:
        raise ValueError(answer)
    at = at or timezone.now()
    method = ConsentMethod.VERBAL_PHONE if via == AnswerVia.TEAM_CALL else ConsentMethod.WHATSAPP
    with transaction.atomic():
        post = Post.objects.select_for_update().select_related("listing").get(pk=post.pk)
        if not post.waiting_for_owner:
            return "already"
        post.owner_answer = answer
        post.owner_answered_at = at
        post.owner_answered_via = via
        post.save(update_fields=["owner_answer", "owner_answered_at", "owner_answered_via"])
        listing = post.listing
        audit.record(
            actor=by,
            action="posting.owner_answer",
            target=listing,
            changes={"answer": answer, "via": via},
        )
        if answer == OwnerAnswer.YES:
            for purpose in (
                ConsentPurpose.MEDIA_CAPTURE,  # the video and photos may be shown
                ConsentPurpose.CONTACT_CALL,  # people who sign in may call
                ConsentPurpose.OWNER_UPDATES,  # the weekly "still free?"
            ):
                _consent(listing, purpose, method, by=by, when=at)
            lifecycle.confirm_availability(
                listing,
                by=by,
                source=(
                    ConfirmationSource.OWNER_CALL
                    if via == AnswerVia.TEAM_CALL
                    else ConfirmationSource.OWNER_WHATSAPP
                ),
                state=AvailabilityState.AVAILABLE_NOW,
                occurred_at=at,
            )
        else:
            reason = {
                OwnerAnswer.NOT_FREE: StateReason.NOT_AVAILABLE,
                OwnerAnswer.NOT_MINE: StateReason.NOT_OWNER_CLAIM,
                OwnerAnswer.NO_ANSWER: StateReason.LISTER_UNREACHABLE,
            }[answer]
            lifecycle.remove(listing, by=None, reason=reason, note=f"Owner: {answer}")
            if answer == OwnerAnswer.NOT_MINE:
                strike(post.poster, 1, "The number's owner said: not my home.", post=post)
    if answer != OwnerAnswer.YES:
        return "closed"
    return advance_safely(post)


# "YES K7Q2" (or HAUDU / ಹೌದು, Kannada for yes), from the owner's own WhatsApp (D-62).
_YES = re.compile(r"^\W*(?:YES|HAUDU|HOUDU|ಹೌದು|OK)\W+([A-Z0-9]{4})\b", re.IGNORECASE)


def code_in(text: str) -> str | None:
    match = _YES.match(text or "")
    return match.group(1).upper() if match else None


def answer_from_whatsapp(sender: str, text: str, *, at: datetime | None = None) -> str | None:
    """A WhatsApp message from `sender` (digits, as Meta gives them): "YES <code>" from the
    owner's own number shows the home. None when it is no such message."""
    code = code_in(text)
    if code is None:
        return None
    post = Post.objects.select_related("listing__lister").filter(code=code).first()
    if post is None:
        return "unknown_code"
    lister = post.listing.lister
    phone_hash = Lister.hash_for("+" + sender.lstrip("+")) if sender else ""
    if lister is None or lister.phone_hash != phone_hash:
        # Someone else sent the code: never counts (only the owner's own number does).
        audit.record(actor=None, action="posting.wrong_number", target=post.listing)
        return "wrong_number"
    return owner_said(post, OwnerAnswer.YES, via=AnswerVia.WHATSAPP_TEXT, at=at)


def answer_from_button(post: Post, payload: str, *, at: datetime | None = None) -> str:
    answer = {
        messages.SHOW_IT: OwnerAnswer.YES,
        messages.NOT_FREE: OwnerAnswer.NOT_FREE,
        messages.NOT_MINE: OwnerAnswer.NOT_MINE,
    }.get(payload)
    if answer is None:
        return "ignored"
    return owner_said(post, answer, via=AnswerVia.WHATSAPP_BUTTON, at=at)


# --- Advance: from a complete post to a shown home ------------------------------------------


def advance(post: Post) -> str:
    """Move a sent post on as far as it can go now. Safe to run any time, any number of times
    (the timer runs it every few minutes). Returns where it stands."""
    from apps.posting import checks, frames  # checks reads the media; frames runs ffmpeg

    post.refresh_from_db()
    listing = post.listing
    listing.refresh_from_db()
    if post.sent_at is None:
        return "not_sent"
    if post.shared and post.owner_answer != OwnerAnswer.YES:
        return "waiting_owner" if not post.owner_answer else "closed"
    if listing.publication_state != PublicationState.DRAFT:
        return listing.publication_state
    media = listing.media.all()
    if media.filter(status__in=(MediaStatus.UPLOADED, MediaStatus.PROCESSING)).exists():
        return "waiting_media"
    frames.photos_from_video(post)
    if lifecycle.missing_for_submit(listing):
        return "waiting_media"
    lifecycle.submit(listing, by=None)
    problems = checks.run(post)
    post.problems = problems
    post.checked_at = timezone.now()
    post.save(update_fields=["problems", "checked_at"])
    if problems:
        audit.record(
            actor=None, action="posting.to_person", target=listing, changes={"problems": problems}
        )
        return "to_person"
    lifecycle.start_review(listing, by=None)
    # The reward comes with the approval itself (on_listing_approved), as for a reviewer's.
    lifecycle.approve(listing, by=None, note="Checked automatically: nothing looked wrong.")
    return "shown"


def advance_safely(post: Post) -> str:
    """advance() in a savepoint: if a step fails (a video ffmpeg can't read, the storage
    is down), the post stays where it was, the failure is logged, and the timer tries again
    within a minute. What happened before (the owner's yes, the Send) is kept."""
    try:
        with transaction.atomic():
            return advance(post)
    except Exception:  # whatever went wrong, the answer that led here must stay
        logger.exception("posting: could not move post %s on", post.pk)
        return "waiting_media"


def on_listing_approved(sender, *, listing: Listing, by: User | None, **kwargs) -> None:
    """lifecycle's listing_approved: a posted home is shown (by the checks or a reviewer)."""
    post = Post.objects.filter(listing=listing).first()
    if post is not None:
        reward(post)
        tell_owner_shown(post)


def tell_owner_shown(post: Post) -> bool:
    """A shared home whose owner heard "we check it first" is shown now: tell the owner. (When
    it was shown at once, the reply to the yes said so already, and nothing more is sent.)
    An owner's own post: "your home is live", with its link and Premium (D-68)."""
    listing = post.listing
    if post.relation == Relation.OWNER and listing.lister_id is not None:
        lister = listing.lister
        lang = lister.preferred_language or "en"
        site = messages.site_url()
        _message, created = enqueue(
            key=f"{messages.POSTER_LIVE}:{post.pk}",
            channel=Channel.WHATSAPP,
            template=messages.POSTER_LIVE,
            lister=lister,
            params={
                "bhk": t(f"choice.bhk.{listing.home.bhk}", lang),
                "area": listing.home.locality.name,
                "link": f"{site}/homes/{listing.public_id}/",
                "premium": f"{site}/premium/?home={listing.public_id}",
                "lang": lang,
            },
            listing=listing,
        )
        return created
    told_checking = OutboxMessage.objects.filter(
        listing=listing, template=messages.OWNER_SHARED_CHECKING
    ).exists()
    if not post.shared or not told_checking or listing.lister_id is None:
        return False
    lister = listing.lister
    lang = (lister.preferred_language if lister else "") or "en"
    _message, created = enqueue(
        key=f"{messages.OWNER_SHARED_LIVE}:{post.pk}",
        channel=Channel.WHATSAPP,
        template=messages.OWNER_SHARED_LIVE,
        lister=lister,
        params={
            "bhk": t(f"choice.bhk.{listing.home.bhk}", lang),
            "area": listing.home.locality.name,
            "lang": lang,
        },
        listing=listing,
    )
    return created


# --- Rewards and strikes (D-65, D-66) --------------------------------------------------------


def reward(post: Post) -> None:
    with transaction.atomic():
        post = Post.objects.select_for_update().get(pk=post.pk)
        if post.rewarded:
            return
        post.rewarded = True
        post.save(update_fields=["rewarded"])
        extra = REWARD_NUMBERS if post.shared else 0
        Contributor.objects.filter(pk=contributor(post.poster).pk).update(
            homes_shown=F("homes_shown") + 1, extra_numbers=F("extra_numbers") + extra
        )


def strike(user: User, count: int, why: str, *, post: Post | None = None) -> Contributor:
    with transaction.atomic():
        person = Contributor.objects.select_for_update().get(pk=contributor(user).pk)
        person.strikes += count
        if person.strikes >= BLOCKED_AT:
            person.standing = Standing.BLOCKED
        elif person.strikes >= CHECKED_AT and person.standing == Standing.GOOD:
            person.standing = Standing.CHECKED
        if post is not None and post.rewarded and post.shared:
            person.extra_numbers = max(0, person.extra_numbers - REWARD_NUMBERS)
        person.save()
        audit.record(
            actor=None,
            action="posting.strike",
            target=post.listing if post else person,
            changes={"strikes": person.strikes, "standing": person.standing},
            note=why,
        )
    return person


# A reviewer or the team took a posted home down for one of these: the poster gets strikes.
FAKE_REASONS = {
    StateReason.BAIT_OR_FAKE: 2,
    StateReason.FRAUD: 2,
    StateReason.NOT_OWNER_CLAIM: 1,
    StateReason.DUPLICATE: 1,
}


def on_listing_closed(sender, *, listing: Listing, reason: str, by: User | None, **kwargs) -> None:
    """lifecycle's listing_closed: a posted home closed as fake by our team -> strikes. (The
    owner's own "not my home" gives its strike in owner_said.)"""
    if by is None or reason not in FAKE_REASONS:
        return
    post = Post.objects.filter(listing=listing).select_related("poster").first()
    if post is None or (post.relation == Relation.OWNER and reason == StateReason.DUPLICATE):
        return
    strike(post.poster, FAKE_REASONS[reason], f"Closed by our team: {reason}.", post=post)


def use_extra_number(user: User) -> bool:
    """Spend one earned owner number (past the daily limit). False when there is none."""
    return bool(
        Contributor.objects.filter(user=user, extra_numbers__gt=0).update(
            extra_numbers=F("extra_numbers") - 1
        )
    )


def extra_numbers(user: User) -> int:
    person = Contributor.objects.filter(user=user).first()
    return person.extra_numbers if person else 0


def forget_poster(user: User) -> None:
    """The person deleted their account: the number's fingerprint and the team's note go,
    except for a person blocked from posting (a new account with that number stays blocked)."""
    Contributor.objects.filter(user=user).exclude(standing=Standing.BLOCKED).update(
        phone_hash="", note=""
    )


# --- The timer -------------------------------------------------------------------------------


def run_timers(now: datetime | None = None) -> dict:
    """Every few minutes (apps/posting/tasks.py): move sent posts on, remind owners once, and
    close shared homes the owner never answered for. Safe to run twice."""
    now = now or timezone.now()
    done = {"advanced": 0, "reminded": 0, "closed": 0}
    sent = Post.objects.filter(sent_at__isnull=False, listing__publication_state="draft")
    for post in sent.select_related("listing"):
        if post.waiting_for_owner:
            if post.asked_at and post.asked_at <= now - OWNER_ANSWER_WITHIN:
                owner_said(post, OwnerAnswer.NO_ANSWER, via=AnswerVia.TIMER, at=now)
                done["closed"] += 1
            elif post.asked_at and post.asked_at <= now - REMIND_AFTER and not post.reminded_at:
                if ask_owner(post, again=True):
                    done["reminded"] += 1
                Post.objects.filter(pk=post.pk).update(reminded_at=now)
            continue
        if advance_safely(post) in ("shown", "to_person"):
            done["advanced"] += 1
    return done


def share_text(post: Post, lang: str, our_number: str) -> str:
    """What the poster sends the owner from their own WhatsApp (free for everyone): the home
    and how to say yes with the code. `our_number`: To-Let's WhatsApp number, digits."""
    params = _ask_params(post)
    link = f"https://wa.me/{our_number}?text=YES%20{post.code}" if our_number else ""
    return t(
        "post.share.text",
        lang,
        bhk=params["bhk"],
        area=params["area"],
        code=post.code or "",
        link=link,
    ).strip()
