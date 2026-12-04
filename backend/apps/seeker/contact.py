"""The phone code -> the owner's number (P4-I04, M7) and "Tell me when one comes" (P4-I14, M10).

Rules (D-19, D-26, ADR-0009 §2.10):
- A seeker = a phone-login account that is active and not staff. Staff, and anyone not signed
  in, get the phone step first: the number never reaches a page before a right code.
- The number shows only for the channels the owner said yes to (call, WhatsApp).
- Each home's number a seeker sees is written down once a day (ContactReveal) plus one audit
  row `contact.reveal`; at most SEEKER_NUMBERS_PER_DAY different homes a day [E]. The same home
  again that day is free (a reload, the back button).
- The phone typed on the first step waits in the visitor's session, encrypted (ADR-0002), only
  until the code is right.
- "Tell me when one comes" saves one search per person (the same search again changes
  nothing), with the seeker's own yes to WhatsApp messages (a ConsentRecord); stopping the
  last one takes that yes back, so no message can go out (the outbox checks it at send time).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import HttpRequest, QueryDict
from django.utils import timezone

from apps.accounts.models import OtpChallenge, User
from apps.core import audit, crypto
from apps.listings.models import ListerRole, Listing
from apps.posting import service as posting
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord
from apps.seeker.models import ContactChannel, ContactReveal, SavedSearch
from apps.seeker.page import has_consent
from apps.seeker.search import Search

PENDING_PHONE = "seeker.phone"  # the session key: the encrypted phone, until the code is right
PENDING_WISH = "seeker.wish"  # the session key: the encrypted wish, until it is saved
# The words shown (and read out) next to the WhatsApp yes; recorded with the yes.
ALERTS_NOTICE_VERSION = "seeker-alerts-v1"


def seeker_of(request: HttpRequest) -> User | None:
    """The signed-in seeker, or None (not signed in, a staff session, a disabled account)."""
    user = request.user
    if user.is_authenticated and user.is_active and not user.is_staff and not user.is_superuser:
        return user
    return None


# --- The pending phone (between the two steps) ------------------------------------------------
def remember_phone(request: HttpRequest, phone: str) -> None:
    request.session[PENDING_PHONE] = crypto.encrypt(phone)


def pending_phone(request: HttpRequest) -> str | None:
    token = request.session.get(PENDING_PHONE)
    if not token:
        return None
    try:
        return crypto.decrypt(token)
    except crypto.DecryptionError:
        return None


def forget_phone(request: HttpRequest) -> None:
    request.session.pop(PENDING_PHONE, None)


def spaced(phone: str) -> str:
    """+919876543210 -> "98765 43210" (how people write a number, F2-07/F2-08)."""
    digits = phone[-10:]
    return f"{digits[:5]} {digits[5:]}"


def resend_wait(phone: str) -> int:
    """Seconds until this phone may ask for a new code (otp_login's one-a-minute rule)."""
    latest = (
        OtpChallenge.objects.filter(phone_hash=crypto.pii_hash(phone))
        .order_by("-created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    if latest is None:
        return 0
    ends = latest + timedelta(seconds=settings.OTP_RESEND_COOLDOWN_SECONDS)
    return max(0, math.ceil((ends - timezone.now()).total_seconds()))


# --- The owner's number -----------------------------------------------------------------------
class DailyLimitError(Exception):
    """The seeker has seen SEEKER_NUMBERS_PER_DAY other homes' numbers today."""


@dataclass(frozen=True)
class Number:
    phone: str  # +91XXXXXXXXXX
    name: str  # the lister's name as our team wrote it, or ""
    role: str
    call: bool  # the owner said yes to calls
    whatsapp: bool  # ... and to WhatsApp
    left_today: int


def channels(listing: Listing) -> tuple[bool, bool]:
    """(call allowed, WhatsApp allowed), from the owner's active yeses (D-19, D-26)."""
    return (
        has_consent(listing, ConsentPurpose.CONTACT_CALL),
        has_consent(listing, ConsentPurpose.CONTACT_WHATSAPP),
    )


def numbers_seen(user: User, day: date) -> int:
    return ContactReveal.objects.filter(user=user, day=day).count()


def reveal(user: User, listing: Listing, channel: str) -> Number:
    """Give `user` the number of `listing`, writing it down (once a day per home). Raises
    DailyLimitError past the daily limit. The caller has checked the owner allowed a channel."""
    call, whatsapp = channels(listing)
    if channel not in ContactChannel.values or not (
        call if channel == ContactChannel.CALL else whatsapp
    ):
        channel = ContactChannel.CALL if call else ContactChannel.WHATSAPP
    now = timezone.now()
    today = timezone.localdate(now)
    limit = settings.SEEKER_NUMBERS_PER_DAY
    with transaction.atomic():
        # One seeker's reveals one after another, so two taps can't both pass the limit.
        User.objects.select_for_update().filter(pk=user.pk).first()
        seen = ContactReveal.objects.filter(user=user, listing=listing, day=today).exists()
        count = numbers_seen(user, today)
        if not seen:
            # Past the daily limit, an owner number earned by sharing a home (ADR-0011 D-66).
            if count >= limit and not posting.use_extra_number(user):
                raise DailyLimitError
            ContactReveal.objects.create(
                user=user, listing=listing, channel=channel, day=today, created_at=now
            )
            # Who saw which home's number, when: never the number itself (ADR-0003, plan §14).
            audit.record(
                actor=user, action="contact.reveal", target=listing, changes={"via": channel}
            )
            count += 1
    lister = listing.lister
    return Number(
        phone=lister.phone,
        name=lister.display_name.strip(),
        role=listing.lister_role or ListerRole.OWNER,
        call=call,
        whatsapp=whatsapp,
        left_today=max(limit - count, 0) + posting.extra_numbers(user),
    )


# --- "Tell me when one comes" ---------------------------------------------------------------
def wish_query(search: Search) -> str:
    """The search's address without the page: the same search is the same wish."""
    return search.query(page=1)


def remember_wish(request: HttpRequest, query: str, work_place: str) -> None:
    request.session[PENDING_WISH] = crypto.encrypt(json.dumps({"q": query, "work": work_place}))


def pending_wish(request: HttpRequest) -> tuple[str, str] | None:
    token = request.session.get(PENDING_WISH)
    if not token:
        return None
    try:
        wish = json.loads(crypto.decrypt(token))
    except crypto.DecryptionError, ValueError:
        return None
    return wish.get("q", ""), wish.get("work", "")


def forget_wish(request: HttpRequest) -> None:
    request.session.pop(PENDING_WISH, None)


def save_wish(user: User, query: str, work_place: str = "") -> SavedSearch:
    """Save the search (once per person) with the seeker's yes to WhatsApp messages."""
    search = Search.from_query(QueryDict(query))
    query = wish_query(search)  # only what the search really understood
    work_place = " ".join(work_place.split())[:80]
    now = timezone.now()
    with transaction.atomic():
        existing = SavedSearch.objects.filter(user=user, query=query, stopped_at=None).first()
        if existing is not None:
            if work_place and work_place != existing.work_place:
                existing.work_place = work_place
                existing.save(update_fields=["work_place"])
            return existing
        consent = (
            ConsentRecord.objects.active()
            .filter(user=user, purpose=ConsentPurpose.SEEKER_ALERTS)
            .first()
        ) or ConsentRecord.objects.create(
            user=user,
            purpose=ConsentPurpose.SEEKER_ALERTS,
            method=ConsentMethod.IN_APP,
            notice_version=ALERTS_NOTICE_VERSION,
            granted_at=now,
        )
        try:
            with transaction.atomic():
                wish = SavedSearch.objects.create(
                    user=user,
                    query=query,
                    listing_type=search.listing_type,
                    bhk=search.bhk or "",
                    max_amount=search.max_amount,
                    max_deposit=search.max_deposit,
                    tenant_type=search.tenant or "",
                    locality=search.area,
                    work_place=work_place,
                    consent=consent,
                    created_at=now,
                )
        except IntegrityError:  # saved by a second tap at the same moment
            return SavedSearch.objects.get(user=user, query=query, stopped_at=None)
        audit.record(actor=user, action="seeker.alert_saved", target=wish)
    return wish


def stop_wish(user: User, public_id: str) -> bool:
    """Stop one of the seeker's own saved searches; with none left, take the yes back."""
    now = timezone.now()
    with transaction.atomic():
        wish = (
            SavedSearch.objects.select_for_update()
            .filter(user=user, public_id=public_id, stopped_at=None)
            .first()
        )
        if wish is None:
            return False
        wish.stopped_at = now
        wish.save(update_fields=["stopped_at"])
        audit.record(actor=user, action="seeker.alert_stopped", target=wish)
        if not SavedSearch.objects.filter(user=user, stopped_at=None).exists():
            ConsentRecord.objects.active().filter(
                user=user, purpose=ConsentPurpose.SEEKER_ALERTS
            ).update(withdrawn_at=now)
    return True


def stop_all_wishes(user: User) -> None:
    """For account deletion: every saved search stops and forgets the work place."""
    SavedSearch.objects.filter(user=user, stopped_at=None).update(stopped_at=timezone.now())
    SavedSearch.objects.filter(user=user).exclude(work_place="").update(work_place="")
