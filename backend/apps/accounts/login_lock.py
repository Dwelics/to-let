"""The login lifetime lock (task P3-I12, ADR-0003 §4).

NIST SP 800-63B §3.2.2 allows at most 100 wrong tries in a row, then the authenticator is
disabled. The daily limits in otp_login.py already allow only 10 wrong codes a day per phone;
this count also survives new codes and new days:
- every wrong code adds one; a right code deletes the row (the count starts again);
- at settings.OTP_MAX_CONSECUTIVE_FAILURES the phone is locked: no new codes (no SMS cost) and
  no logins, until staff unlock it in the ops console;
- the lock and every unlock are audited with the count only (never the phone).

The callers in otp_login.py hold the phone's advisory lock, so two requests for one phone
never count at the same time.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import QuerySet

from apps.accounts.models import LoginLock
from apps.core import audit

logger = logging.getLogger(__name__)

# A count that is not locked is forgotten after this long without a wrong code [E]. Ten wrong
# codes a day at most, so this lets an attacker try about 100 codes every 3 months (1 in
# 10,000 of the million codes): the count is not about one day, and the row is personal data.
IDLE_COUNT_RETENTION = timedelta(days=90)


def is_locked(phone_hash: str) -> bool:
    return LoginLock.objects.filter(phone_hash=phone_hash, locked_at__isnull=False).exists()


def count_failure(phone_hash: str, now: datetime) -> bool:
    """One more wrong code in a row. Returns True when this one locked the phone."""
    lock, _ = LoginLock.objects.get_or_create(
        phone_hash=phone_hash, defaults={"created_at": now, "updated_at": now}
    )
    lock.failures += 1
    lock.updated_at = now
    fields = ["failures", "updated_at"]
    locks_now = lock.locked_at is None and lock.failures >= settings.OTP_MAX_CONSECUTIVE_FAILURES
    if locks_now:
        lock.locked_at = now
        fields.append("locked_at")
    lock.save(update_fields=fields)
    if locks_now:
        audit.record(
            actor=None, action="login.locked", target=lock, changes={"failures": lock.failures}
        )
        logger.warning(
            "Phone login %s locked after %s wrong codes in a row", lock.pk, lock.failures
        )
    return locks_now


def reset(phone_hash: str) -> None:
    """A right code: the count starts again. (A locked phone never gets this far.)"""
    LoginLock.objects.filter(phone_hash=phone_hash, locked_at__isnull=True).delete()


def unlock(locks: QuerySet[LoginLock], *, by) -> int:
    """Staff unlock (ops console). Only locked rows; each is audited, then deleted, so the
    count starts again from zero. Returns how many were unlocked."""
    unlocked = 0
    with transaction.atomic():
        for lock in locks.select_for_update().filter(locked_at__isnull=False):
            audit.record(
                actor=by,
                action="login.unlocked",
                target=lock,
                changes={"failures": lock.failures},
            )
            lock.delete()
            unlocked += 1
    return unlocked


def purge_idle_counts(now: datetime) -> int:
    """Forget counts that are not locked and saw no wrong code for IDLE_COUNT_RETENTION.
    Locked rows stay until staff unlock them."""
    deleted, _ = LoginLock.objects.filter(
        locked_at__isnull=True, updated_at__lt=now - IDLE_COUNT_RETENTION
    ).delete()
    return deleted
