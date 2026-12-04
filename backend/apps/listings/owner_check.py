"""The owner's weekly "Is your home still free?" (P4-I06, plan M6; D-37).

Every day (apps/listings/tasks.py) a shown home whose owner last said "free" 5 days ago gets a
WhatsApp message with three buttons (Still free / Rented / Call me), a reminder at 6 days, and
"your home is hidden: still free?" when it has expired. Only owners who said yes to these
messages (ConsentPurpose.OWNER_UPDATES) get them; the outbox keeps one message per home per
cycle (its key) and never sends at night. Demo homes never get messages.

The owner's tap comes back through the WhatsApp webhook (apps/outbox/webhook.py) to `answer`.
Until the WhatsApp account exists, the team phones the owners from the back office's "Homes to
confirm" list (apps/listings/admin.py), which uses the same lifecycle calls.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.utils import timezone

from apps.core import audit
from apps.core.words import t
from apps.listings import lifecycle
from apps.listings.models import (
    AvailabilityState,
    ConfirmationSource,
    Listing,
    PublicationState,
    Source,
)
from apps.outbox import messages
from apps.outbox.models import Channel
from apps.outbox.service import enqueue
from apps.privacy.models import ConsentPurpose

ASK_AFTER = timedelta(days=5)  # [E] ask before the 7-day window closes
ASK_AGAIN_AFTER = timedelta(days=6)  # [E] one reminder when there is no answer
EXPIRED_ASK_WITHIN = timedelta(days=7)  # [E] ask an expired home's owner during a week


def params_for(listing: Listing) -> dict:
    lister = listing.lister
    lang = getattr(lister, "preferred_language", "en") or "en"
    return {
        "name": (lister.display_name if lister else "") or "",
        "bhk": t(f"choice.bhk.{listing.home.bhk}", lang),
        "area": listing.home.locality.name,
        "lang": lang,
    }


def _ask(listing: Listing, template: str, key: str) -> bool:
    _message, created = enqueue(
        key=key,
        channel=Channel.WHATSAPP,
        template=template,
        lister=listing.lister,
        params=params_for(listing),
        consent_purpose=ConsentPurpose.OWNER_UPDATES,
        listing=listing,
    )
    return created


def queue_owner_checks(now: datetime | None = None) -> dict:
    """Queue today's questions; safe to run again (the keys keep one message per cycle)."""
    now = now or timezone.now()
    counts = {"asked": 0, "reminded": 0, "expired": 0}
    real = Listing.objects.exclude(source=Source.DEMO).filter(lister__isnull=False)
    due = real.filter(
        publication_state=PublicationState.PUBLISHED, last_confirmed_at__lt=now - ASK_AFTER
    ).select_related("home__locality", "lister")
    for listing in due:
        again = listing.last_confirmed_at < now - ASK_AGAIN_AFTER
        template = messages.OWNER_CHECK_AGAIN if again else messages.OWNER_CHECK
        key = (
            f"owner_check:{listing.pk}:{listing.last_confirmed_at.isoformat()}:{2 if again else 1}"
        )
        if _ask(listing, template, key):
            counts["reminded" if again else "asked"] += 1
    expired = real.filter(
        publication_state=PublicationState.EXPIRED,
        state_changed_at__gte=now - EXPIRED_ASK_WITHIN,
    ).select_related("home__locality", "lister")
    for listing in expired:
        key = f"owner_expired:{listing.pk}:{listing.state_changed_at.isoformat()}"
        if _ask(listing, messages.OWNER_EXPIRED, key):
            counts["expired"] += 1
    return counts


def still_due(message) -> str | None:
    """Just before sending (apps/outbox/messages.py): a reason not to, or None."""
    listing = message.listing
    if listing is None:
        return "no_home"
    listing.refresh_from_db()
    if message.template == messages.OWNER_EXPIRED:
        return None if listing.publication_state == PublicationState.EXPIRED else "not_expired"
    if listing.publication_state != PublicationState.PUBLISHED:
        return "not_shown"
    if listing.last_confirmed_at and listing.last_confirmed_at > message.created_at:
        return "answered"
    return None


def answer(listing: Listing, code: str, *, at: datetime | None = None) -> str:
    """The owner's tap: "still_free", "rented" or "call_me". Returns what we did."""
    at = at or timezone.now()
    if code == messages.STILL_FREE:
        lifecycle.confirm_availability(
            listing,
            by=None,
            source=ConfirmationSource.OWNER_WHATSAPP,
            state=AvailabilityState.AVAILABLE_NOW,
            occurred_at=min(at, timezone.now()),
        )
        return "confirmed"
    if code == messages.RENTED:
        lifecycle.mark_rented(
            listing,
            by=None,
            source=ConfirmationSource.OWNER_WHATSAPP,
            occurred_at=min(at, timezone.now()),
        )
        return "rented"
    if code == messages.CALL_ME:
        audit.record(actor=None, action="owner.call_me", target=listing)
        return "call_me"
    return "unknown"
