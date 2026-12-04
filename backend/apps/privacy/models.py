"""Consent records (DPDP): who agreed to what, when, how, and who recorded it.

A consent is never deleted or edited away: withdrawing it sets `withdrawn_at`, so we can
always prove what was allowed at any moment. The admin blocks deletes.
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.core.pii import INTERNAL, PERSONAL, PrivacyClass


class ConsentPurpose(models.TextChoices):
    CONTACT_CALL = "contact_call", "Show my number to logged-in seekers for calls (D-19)"
    CONTACT_WHATSAPP = "contact_whatsapp", "Show my number for WhatsApp chat (D-26)"
    MEDIA_CAPTURE = "media_capture", "Photos/videos of the home may be taken and published"
    PRIVACY_NOTICE = "privacy_notice", "Accepted the privacy notice"
    # WhatsApp needs the owner's opt-in before our business-started messages (D-37, P4-I06).
    OWNER_UPDATES = "owner_updates", "Weekly 'still free?' WhatsApp check from our team"
    # A seeker's yes on "Tell me when one comes" (P4-I14, M10): a WhatsApp message when a
    # matching home comes. Messages check it at send time (apps/outbox).
    SEEKER_ALERTS = "seeker_alerts", "WhatsApp message when a matching home comes"


class ConsentMethod(models.TextChoices):
    VERBAL_PHONE = "verbal_phone", "Verbal, on a phone call (recorded by staff)"
    VERBAL_IN_PERSON = "verbal_in_person", "Verbal, in person (recorded by staff)"
    IN_APP = "in_app", "In the app or website"
    WRITTEN = "written", "Written / signed"
    # The owner's own yes on WhatsApp, from the owner's own number (ADR-0011 D-62).
    WHATSAPP = "whatsapp", "On WhatsApp, from the owner's own number"


# Purposes that only a lister (owner, broker, caretaker) can give.
LISTER_PURPOSES = (
    ConsentPurpose.CONTACT_CALL,
    ConsentPurpose.CONTACT_WHATSAPP,
    ConsentPurpose.MEDIA_CAPTURE,
    ConsentPurpose.OWNER_UPDATES,
)


class ConsentQuerySet(models.QuerySet):
    def active(self) -> ConsentQuerySet:
        return self.filter(withdrawn_at__isnull=True)


class ConsentRecord(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="consents",
    )
    lister = models.ForeignKey(
        "listings.Lister",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="consents",
    )
    listing = models.ForeignKey(
        "listings.Listing",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="consents",
        help_text="Required for media consent; empty means the consent covers all listings.",
    )
    purpose = models.CharField(max_length=30, choices=ConsentPurpose.choices)
    method = models.CharField(max_length=20, choices=ConsentMethod.choices)
    notice_version = models.CharField(
        max_length=20, help_text="Version of the text shown or read out, e.g. 'owner-call-v1'."
    )
    granted_at = models.DateTimeField(default=timezone.now)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The staff member who took a verbal consent.",
    )
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ConsentQuerySet.as_manager()

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "user": PERSONAL,
        "lister": PERSONAL,
        "listing": INTERNAL,
        "purpose": PERSONAL,
        "method": PERSONAL,
        "notice_version": INTERNAL,
        "granted_at": PERSONAL,
        "withdrawn_at": PERSONAL,
        "recorded_by": INTERNAL,
        "note": PERSONAL,
        "created_at": INTERNAL,
    }

    class Meta:
        indexes = (
            models.Index(fields=["lister", "purpose"], name="consent_lister_purpose_idx"),
            models.Index(fields=["user", "purpose"], name="consent_user_purpose_idx"),
        )
        constraints = (
            models.CheckConstraint(
                condition=Q(user__isnull=False, lister__isnull=True)
                | Q(user__isnull=True, lister__isnull=False),
                name="consent_exactly_one_subject",
            ),
            models.CheckConstraint(
                condition=~Q(purpose__in=LISTER_PURPOSES) | Q(lister__isnull=False),
                name="consent_lister_purpose_needs_lister",
            ),
            models.CheckConstraint(
                condition=~Q(purpose=ConsentPurpose.MEDIA_CAPTURE) | Q(listing__isnull=False),
                name="consent_media_needs_listing",
            ),
            models.CheckConstraint(
                condition=Q(withdrawn_at__isnull=True) | Q(withdrawn_at__gte=F("granted_at")),
                name="consent_withdrawn_after_granted",
            ),
        )

    def __str__(self) -> str:
        state = "withdrawn" if self.withdrawn_at else "active"
        return f"{self.get_purpose_display()} ({state})"

    @property
    def is_active(self) -> bool:
        return self.withdrawn_at is None

    def withdraw(self, when=None) -> None:
        """Mark the consent as withdrawn (the record itself is kept as proof)."""
        self.withdrawn_at = when or timezone.now()
        self.save(update_fields=["withdrawn_at"])
