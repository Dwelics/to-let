"""One message to one person, waiting to be sent or already sent (task P3-I08).

Rules the outbox keeps (plan §13: "one message per listing per window", quiet hours):
- an idempotency key is unique: queueing the same message twice keeps one row, so nothing is
  sent twice (for example "owner_check:<listing>:<ISO week>");
- the recipient is a lister or a user, never a copied phone number: the number is read at send
  time, so a changed number is used and a deleted account gets nothing;
- a message that needs a permission (e.g. the owner's weekly WhatsApp check, D-37) names the
  consent purpose, and is sent only while that consent is active.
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
        max_length=60, help_text="Which message (a copy-deck key or a provider template name)."
    )
    params = models.JSONField(default=dict, blank=True, help_text="The template's placeholders.")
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
        indexes = (models.Index(fields=["status", "next_attempt_at"], name="outbox_due_idx"),)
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
