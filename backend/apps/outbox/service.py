"""The outbox: queue a message once, send it once, never at night (task P3-I08).

- enqueue(): the same idempotency key twice keeps ONE message (get_or_create on a unique key).
- send_due(): sends what is due, one row at a time under a row lock that other workers skip
  (SELECT ... FOR UPDATE SKIP LOCKED), so two workers never send the same message. Between 9 pm
  and 8 am in India nothing is sent: due messages move to 8 am (plan §13, [E]). A refusal is
  retried with growing waits; after MAX_ATTEMPTS (or a final refusal) the message gives up.
- Delivery is "at least once": if a worker dies after the provider said yes but before our
  commit, that one message can go again. Providers' delivery webhooks (P4-I06) can confirm.
- Just before sending, a template's own check (apps/outbox/messages.py) may say the message has
  no point any more (the owner answered meanwhile, the homes are not shown now): it is
  cancelled with that reason, never sent.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.outbox import messages
from apps.outbox.models import AlertedHome, Channel, InboundMessage, MessageStatus, OutboxMessage
from apps.outbox.senders import SendError, get_sender
from apps.privacy.models import ConsentPurpose, ConsentRecord

logger = logging.getLogger(__name__)

INDIA = ZoneInfo("Asia/Kolkata")
QUIET_FROM, QUIET_UNTIL = time(21, 0), time(8, 0)  # [E] plan §13: no pings 9 pm - 8 am
MAX_ATTEMPTS = 5  # [E]
RETRY_WAITS = (  # [E] after the 1st, 2nd, 3rd, 4th refusal
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
)
FINISHED_KEPT = timedelta(days=90)  # [E] until the retention design (P2-D08)
# Which homes a seeker heard about: long enough that a home is not told twice [E].
ALERTED_KEPT = timedelta(days=180)
SEND_PER_RUN = 50


def enqueue(
    *,
    key: str,
    channel: str,
    template: str,
    lister=None,
    user=None,
    params: dict | None = None,
    consent_purpose: str = "",
    not_before: datetime | None = None,
    listing=None,
) -> tuple[OutboxMessage, bool]:
    """Queue one message. Returns (message, created); the same key again returns the first."""
    if (lister is None) == (user is None):
        raise ValueError("A message goes to exactly one lister or one user.")
    if channel not in Channel.values:
        raise ValueError(f"Unknown channel {channel!r}.")
    if consent_purpose and consent_purpose not in ConsentPurpose.values:
        raise ValueError(f"Unknown consent purpose {consent_purpose!r}.")
    return OutboxMessage.objects.get_or_create(
        idempotency_key=key,
        defaults={
            "channel": channel,
            "template": template,
            "lister": lister,
            "user": user,
            "params": params or {},
            "listing": listing,
            "consent_purpose": consent_purpose,
            "next_attempt_at": not_before or timezone.now(),
        },
    )


def is_quiet(moment: datetime) -> bool:
    local = moment.astimezone(INDIA).time()
    return local >= QUIET_FROM or local < QUIET_UNTIL


def quiet_ends(moment: datetime) -> datetime:
    """The next 8 am in India after `moment` (during the quiet hours)."""
    local = moment.astimezone(INDIA)
    end = local.replace(hour=QUIET_UNTIL.hour, minute=0, second=0, microsecond=0)
    return end + timedelta(days=1) if local.time() >= QUIET_FROM else end


def send_due(now: datetime | None = None, limit: int = SEND_PER_RUN) -> Counter:
    """Send the messages that are due. Safe to run often and on several workers at once."""
    now = now or timezone.now()
    counts: Counter = Counter()
    if is_quiet(now):
        counts["moved_to_morning"] = OutboxMessage.objects.filter(
            status=MessageStatus.PENDING, next_attempt_at__lte=now
        ).update(next_attempt_at=quiet_ends(now))
        return counts
    sender = get_sender()
    for _ in range(limit):
        with transaction.atomic():
            # Lock only the message row (`of`): PostgreSQL can't lock the optional side of
            # the joins to the lister and the user.
            message = (
                OutboxMessage.objects.select_for_update(skip_locked=True, of=("self",))
                .filter(status=MessageStatus.PENDING, next_attempt_at__lte=now)
                .select_related("lister", "user")
                .order_by("next_attempt_at", "pk")
                .first()
            )
            if message is None:
                break
            counts[_send_one(message, sender, now)] += 1
    return counts


def _send_one(message: OutboxMessage, sender, now: datetime) -> str:
    phone = _phone(message)
    if not phone:
        return _stop(message, MessageStatus.CANCELLED, "no_recipient")
    if message.consent_purpose and not _consent_active(message):
        return _stop(message, MessageStatus.CANCELLED, "no_consent")
    reason = messages.recheck(message)
    if reason:
        return _stop(message, MessageStatus.CANCELLED, reason)
    message.attempts += 1
    try:
        provider_id = sender.send(
            channel=message.channel, phone=phone, template=message.template, params=message.params
        )
    except SendError as error:
        return _refused(message, error.code, final=error.final, now=now)
    except Exception:  # the provider's library failed in a way we didn't expect: try again later
        logger.exception("outbox: sender failed unexpectedly for message %s", message.pk)
        return _refused(message, "unexpected", final=False, now=now)
    message.status = MessageStatus.SENT
    message.sent_at = now
    message.last_error = ""
    message.provider_message_id = str(provider_id or "")[:100]
    message.save(
        update_fields=[
            "status",
            "sent_at",
            "attempts",
            "last_error",
            "provider_message_id",
            "params",  # a check may have brought a param up to date
        ]
    )
    return "sent"


def _refused(message: OutboxMessage, code: str, *, final: bool, now: datetime) -> str:
    message.last_error = code[:40]
    if final or message.attempts >= MAX_ATTEMPTS:
        message.status = MessageStatus.FAILED
        message.save(update_fields=["status", "attempts", "last_error"])
        return "gave_up"
    wait = RETRY_WAITS[min(message.attempts, len(RETRY_WAITS)) - 1]
    message.next_attempt_at = now + wait
    message.save(update_fields=["attempts", "last_error", "next_attempt_at"])
    return "retry_later"


def _stop(message: OutboxMessage, status: str, code: str) -> str:
    message.status, message.last_error = status, code[:40]
    message.save(update_fields=["status", "last_error"])
    return code


def _phone(message: OutboxMessage) -> str | None:
    """Read the number now: a changed number is used; a deleted account gets nothing."""
    if message.lister is not None:
        return message.lister.phone or None
    user = message.user
    return (user.phone or None) if user is not None and user.is_active else None


def _consent_active(message: OutboxMessage) -> bool:
    subject = {"lister": message.lister} if message.lister else {"user": message.user}
    return (
        ConsentRecord.objects.active().filter(purpose=message.consent_purpose, **subject).exists()
    )


def purge_finished(now: datetime | None = None) -> int:
    """Delete messages that finished (sent, gave up, cancelled) more than FINISHED_KEPT ago."""
    now = now or timezone.now()
    deleted, _ = (
        OutboxMessage.objects.exclude(status=MessageStatus.PENDING)
        .filter(created_at__lt=now - FINISHED_KEPT)
        .delete()
    )
    return deleted


def purge_inbound(now: datetime | None = None) -> int:
    """Forget the ids of messages people sent us more than FINISHED_KEPT ago (Meta repeats a
    delivery for a few days at most)."""
    now = now or timezone.now()
    deleted, _ = InboundMessage.objects.filter(received_at__lt=now - FINISHED_KEPT).delete()
    return deleted


def purge_alerted(now: datetime | None = None) -> int:
    """Forget which homes a seeker heard about after ALERTED_KEPT."""
    now = now or timezone.now()
    deleted, _ = AlertedHome.objects.filter(created_at__lt=now - ALERTED_KEPT).delete()
    return deleted
