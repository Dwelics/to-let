"""One message to one person, waiting to be sent or already sent (task P3-I08), and what
comes back (P4-I06, P4-I07).

Rules the outbox keeps (plan §13: "one message per listing per window", quiet hours):
- an idempotency key is unique: queueing the same message twice keeps one row, so nothing is
  sent twice (for example "owner_check:<listing>:<answer time>:1");
- the recipient is a lister or a user, never a copied phone number: the number is read at send
  time, so a changed number is used and a deleted account gets nothing;
- a message that needs a permission (e.g. the owner's weekly WhatsApp check, D-37) names the
  consent purpose, and is sent only while that consent is active.

The template keys and their params: apps/outbox/messages.py.
- InboundMessage: a message a person sent us (the WhatsApp webhook), kept so each is handled
  once.
- AlertedHome: a home we told a seeker about ("Tell me when one comes"), so each home is told
  once per person.
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.pii import INTERNAL, PERSONAL, PrivacyClass


class Channel(models.TextChoices):
    WHATSAPP = "whatsapp", "WhatsApp"
    SMS = "sms", "SMS"


class MessageStatus(models.TextChoices):
    PENDING = "pending", "Waiting to be sent"
    SENT = "sent", "Sent"
    FAILED = "failed", "Gave up after retries"
    CANCELLED = "cancelled", "Not sent (no number or no permission)"


class OutboxMessage(models.Model):
    idempotency_key = models.CharField(
        max_length=120,
        unique=True,
        help_text="Same key = the same message (sent once). Never holds personal data.",
    )
    channel = models.CharField(max_length=10, choices=Channel.choices)
    lister = models.ForeignKey(
        "listings.Lister", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
    )
    template = models.CharField(
        max_length=60, help_text="Which message: a template key of apps/outbox/messages.py."
    )
    params = models.JSONField(default=dict, blank=True, help_text="The template's placeholders.")
    listing = models.ForeignKey(
        "listings.Listing",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The home the message is about (the owner's weekly check), if one.",
    )
    consent_purpose = models.CharField(
        max_length=30,
        blank=True,
        help_text="Send only while the lister's consent for this purpose is active.",
    )
    status = models.CharField(
        max_length=10, choices=MessageStatus.choices, default=MessageStatus.PENDING
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    last_error = models.CharField(max_length=40, blank=True, help_text="A code, never a text.")
    provider_message_id = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "idempotency_key": INTERNAL,
        "channel": INTERNAL,
        "lister": INTERNAL,
        "user": INTERNAL,
        "template": INTERNAL,
        # Placeholders may hold a first name or an area: staff only, deleted with the message.
        "params": PERSONAL,
        "listing": INTERNAL,
        "consent_purpose": INTERNAL,
        "status": INTERNAL,
        "attempts": INTERNAL,
        "next_attempt_at": INTERNAL,
        "last_error": INTERNAL,
        "provider_message_id": INTERNAL,
        "created_at": INTERNAL,
        "sent_at": INTERNAL,
    }

    class Meta:
        indexes = (
            models.Index(fields=["status", "next_attempt_at"], name="outbox_due_idx"),
            # A WhatsApp button reply names the message it answers (the webhook, P4-I06).
            models.Index(fields=["provider_message_id"], name="outbox_provider_id_idx"),
        )
        constraints = (
            # Exactly one recipient: a lister (owners) or a user (seekers).
            models.CheckConstraint(
                condition=(Q(lister__isnull=False) & Q(user__isnull=True))
                | (Q(lister__isnull=True) & Q(user__isnull=False)),
                name="outbox_one_recipient",
            ),
            models.CheckConstraint(
                condition=~Q(status=MessageStatus.SENT) | Q(sent_at__isnull=False),
                name="outbox_sent_has_time",
            ),
        )

    def __str__(self) -> str:
        return f"{self.template} · {self.get_status_display()}"


class InboundMessage(models.Model):
    """A message a person sent us on WhatsApp (the webhook, P4-I06): kept only so that each one
    is handled once, because Meta may deliver the same message again. No phone number and no
    words are kept: `outcome` says what we did with it."""

    provider_message_id = models.CharField(max_length=100, unique=True)
    kind = models.CharField(max_length=20, help_text="Meta's message type: button, text, ...")
    outcome = models.CharField(max_length=30, blank=True, help_text="What we did, as a code.")
    reply_to = models.ForeignKey(
        OutboxMessage,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Our message this one answers (a button tapped on it).",
    )
    received_at = models.DateTimeField(default=timezone.now)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "provider_message_id": INTERNAL,
        "kind": INTERNAL,
        # "rented", "stop": what one person told us.
        "outcome": PERSONAL,
        "reply_to": INTERNAL,
        "received_at": INTERNAL,
    }

    def __str__(self) -> str:
        return f"{self.kind} · {self.outcome or 'new'}"


class AlertedHome(models.Model):
    """A home we told a seeker about in a "Tell me when one comes" message (P4-I07): each home
    once per person. Written only by apps/seeker/alerts.py."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    listing = models.ForeignKey("listings.Listing", on_delete=models.CASCADE, related_name="+")
    message = models.ForeignKey(
        OutboxMessage,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The day's message that named it (gone after the outbox's clean-up).",
    )
    created_at = models.DateTimeField(default=timezone.now)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "user": PERSONAL,
        # Which homes a person heard about says what they look for.
        "listing": PERSONAL,
        "message": INTERNAL,
        "created_at": PERSONAL,
    }

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("user", "listing"), name="alerted_home_once"),
        )

    def __str__(self) -> str:
        return f"Home {self.listing_id} told to user {self.user_id}"
