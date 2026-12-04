"""The freshness timers (docs/lifecycle-v1.md §5, task P3-I08). Cron times are in UTC.

Every hour: a shown home without a confirmation for 7 days (or whose move-in date passed) is
marked "needs a fresh confirmation"; after 21 days it stops being shown (expired). Both calls
live in apps/listings/lifecycle.py, are safe to run twice, and re-check everything under a row
lock; the queries below only pick the candidates. Search never depends on this job: it checks
the confirmation's age itself (`confirmed_available()`).
"""

from __future__ import annotations

import logging
from collections import Counter

from django.db.models import Q
from django.utils import timezone
from procrastinate.contrib.django import app

from apps.listings import lifecycle, owner_check
from apps.listings.freshness import CONFIRMATION_VALID, EXPIRE_AFTER
from apps.listings.models import AvailabilityState, Listing, PublicationState

logger = logging.getLogger(__name__)


def run_freshness_timers() -> dict:
    now = timezone.now()
    counts: Counter = Counter()
    unconfirmed = Q(last_confirmed_at__isnull=True) | Q(
        last_confirmed_at__lt=now - CONFIRMATION_VALID
    )
    dated = Q(
        availability_state__in=(AvailabilityState.AVAILABLE_FROM, AvailabilityState.OCCUPIED_UNTIL)
    )
    to_check = (
        Listing.objects.filter(publication_state=PublicationState.PUBLISHED)
        .exclude(availability_state=AvailabilityState.VERIFICATION_REQUIRED)
        .filter(unconfirmed | dated)
    )
    for listing in to_check.order_by("pk"):
        try:
            if lifecycle.require_verification(listing):
                counts["verification_required"] += 1
        except lifecycle.TransitionError as error:  # e.g. a move-in date still ahead
            counts[error.code] += 1
    stale = Q(last_confirmed_at__isnull=True) | Q(last_confirmed_at__lt=now - EXPIRE_AFTER)
    to_expire = Listing.objects.filter(
        publication_state__in=(PublicationState.PUBLISHED, PublicationState.PAUSED)
    ).filter(stale)
    for listing in to_expire.order_by("pk"):
        try:
            if lifecycle.expire(listing):
                counts["expired"] += 1
        except lifecycle.TransitionError as error:  # "held": our team's hold never expires
            counts[error.code] += 1
    return dict(counts)


# Every hour at minute 7.
@app.periodic(cron="7 * * * *", periodic_id="freshness-timers")
@app.task(name="listings.freshness_timers", lock="freshness-timers", queueing_lock="freshness")
def freshness_timers(timestamp: int) -> dict:
    counts = run_freshness_timers()
    if counts:
        logger.info("freshness: %s", counts)
    return counts


# Every day at 03:30 UTC (09:00 in India): the owners' weekly "still free?" (P4-I06). The outbox
# sends them; never at night.
@app.periodic(cron="30 3 * * *", periodic_id="owner-checks")
@app.task(name="listings.owner_checks", queueing_lock="owner-checks")
def owner_checks(timestamp: int) -> dict:
    counts = owner_check.queue_owner_checks()
    if any(counts.values()):
        logger.info("owner checks: %s", counts)
    return counts
