"""What happened? (P4-I05, plan M8): after a seeker saw a home's number, we ask once how it went.

The homes a signed-in seeker saw a number for in the last 30 days, the latest first; one answer
per home (CallOutcome). "Free" and "rented" go to the lifecycle as the seeker's outcome ("free"
refreshes the home's confirmation; two "rented" from different seekers within 72 hours pause
it); "moving in" counts as rented for the home and as a move for the pilot's numbers.
"""

from __future__ import annotations

import contextlib
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core import audit
from apps.listings import lifecycle
from apps.seeker.models import CallAnswer, CallOutcome, ContactReveal

ASK_WITHIN = timedelta(days=30)  # [E]
ASK_AFTER = timedelta(hours=24)  # [E] the nudge waits a day after the number was seen
OUTCOME_FOR = {
    CallAnswer.FREE: lifecycle.SeekerOutcome.AVAILABLE,
    CallAnswer.RENTED: lifecycle.SeekerOutcome.RENTED,
    CallAnswer.MOVING_IN: lifecycle.SeekerOutcome.RENTED,
}


def called_homes(user, now=None) -> list[tuple[ContactReveal, CallOutcome | None]]:
    """(the latest number seen, the answer if any) per home, the latest first."""
    now = now or timezone.now()
    reveals = (
        ContactReveal.objects.filter(user=user, created_at__gte=now - ASK_WITHIN)
        .select_related("listing__home__locality")
        .order_by("-created_at")
    )
    answers = {a.listing_id: a for a in CallOutcome.objects.filter(user=user)}
    seen, found = set(), []
    for reveal in reveals:
        if reveal.listing_id in seen:
            continue
        seen.add(reveal.listing_id)
        found.append((reveal, answers.get(reveal.listing_id)))
    return found


def waiting(user, now=None) -> bool:
    """Is there a home this seeker called about a day or more ago and hasn't answered for?"""
    now = now or timezone.now()
    answered = CallOutcome.objects.filter(user=user).values("listing_id")
    return (
        ContactReveal.objects.filter(
            user=user,
            created_at__gte=now - ASK_WITHIN,
            created_at__lte=now - ASK_AFTER,
        )
        .exclude(listing_id__in=answered)
        .exists()
    )


def record_answer(user, listing, answer: str) -> CallOutcome | None:
    """Keep the answer (once) and tell the lifecycle. None when it was answered already."""
    if answer not in CallAnswer.values:
        raise ValueError(answer)
    if not ContactReveal.objects.filter(user=user, listing=listing).exists():
        raise PermissionError("no number was seen for this home")
    try:
        with transaction.atomic():
            outcome = CallOutcome.objects.create(user=user, listing=listing, answer=answer)
            audit.record(
                actor=user,
                action="seeker.call_outcome",
                target=listing,
                changes={"answer": [None, answer]},
            )
    except IntegrityError:
        return None
    if answer in OUTCOME_FOR:
        # The home may have moved on meanwhile (closed, removed): the answer still counts.
        with contextlib.suppress(lifecycle.TransitionError):
            lifecycle.record_seeker_outcome(listing, seeker=user, outcome=OUTCOME_FOR[answer])
    return outcome
