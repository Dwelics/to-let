"""What a seeker leaves behind on the website (P4-I04, P4-I14; docs/data-model-v1.md §4).

- ContactReveal: who saw which home's number, and when (D-19, D-26). One row per seeker, home
  and India day: the daily limit counts them, and the team can ask "what happened?" (P4-I05).
- SavedSearch: "Tell me when one comes" (M10): one search a seeker wants to hear about, saved
  only after the phone code and the seeker's own yes to WhatsApp messages. Our team matches by
  hand in the pilot (the back office lists them); the automatic message is P4-I07.

Neither ever reaches a public page.
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.ids import new_public_id
from apps.core.pii import INTERNAL, PERSONAL, PrivacyClass
from apps.listings.models import Bhk, ListingType, TenantType


class ContactChannel(models.TextChoices):
    CALL = "call", "Call"
    WHATSAPP = "whatsapp", "WhatsApp"


class ContactReveal(models.Model):
    """A seeker saw a home's number (after the phone code). Written only by
    apps/seeker/contact.py; never changed afterwards."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="contact_reveals"
    )
    listing = models.ForeignKey(
        "listings.Listing", on_delete=models.PROTECT, related_name="contact_reveals"
    )
    channel = models.CharField(
        max_length=10, choices=ContactChannel.choices, help_text="The button the seeker tapped."
    )
    day = models.DateField(help_text="The day in India: the daily limit counts these.")
    created_at = models.DateTimeField(default=timezone.now)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "user": PERSONAL,
        "listing": INTERNAL,
        "channel": PERSONAL,
        "day": PERSONAL,
        "created_at": PERSONAL,
    }

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("user", "listing", "day"), name="contact_reveal_once_a_day"
            ),
        )
        indexes = (models.Index(fields=("user", "day"), name="contact_reveal_user_day_idx"),)

    def __str__(self) -> str:
        return f"Number of {self.listing_id} seen on {self.day}"


class CallAnswer(models.TextChoices):
    FREE = "free", "It was free"
    RENTED = "rented", "Already rented"
    NO_ANSWER = "no_answer", "The owner didn't answer"
    MOVING_IN = "moving_in", "Moving in"


class CallOutcome(models.Model):
    """ "What happened?" after a seeker saw a home's number (P4-I05, plan M8): one answer per
    person and home. "Free" and "rented" are evidence for the home (the lifecycle's seeker
    outcome; two "rented" pause it); every answer feeds the ghost rate and the moves (G6)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="call_outcomes"
    )
    listing = models.ForeignKey(
        "listings.Listing", on_delete=models.PROTECT, related_name="call_outcomes"
    )
    answer = models.CharField(max_length=10, choices=CallAnswer.choices)
    created_at = models.DateTimeField(default=timezone.now)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "user": PERSONAL,
        "listing": INTERNAL,
        "answer": PERSONAL,
        "created_at": PERSONAL,
    }

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("user", "listing"), name="call_outcome_once"),
        )

    def __str__(self) -> str:
        return f"{self.get_answer_display()} · home {self.listing_id}"


class SavedSearch(models.Model):
    """ "Tell me when one comes": the search's choices (as /homes/?… has them), the seeker,
    and the permission that lets us send the message."""

    public_id = models.CharField(max_length=12, unique=True, default=new_public_id, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="saved_searches"
    )
    query = models.CharField(
        max_length=200, help_text="The search's address, e.g. type=rent&bhk=2bhk&max=25000."
    )
    listing_type = models.CharField(max_length=10, choices=ListingType.choices)
    bhk = models.CharField(max_length=10, choices=Bhk.choices, blank=True)
    max_amount = models.PositiveIntegerField(null=True, blank=True)
    max_deposit = models.PositiveIntegerField(null=True, blank=True)
    tenant_type = models.CharField(max_length=20, choices=TenantType.choices, blank=True)
    locality = models.ForeignKey(
        "listings.Locality", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    work_place = models.CharField(
        max_length=80, blank=True, help_text="Optional: where the seeker works (H5's cheap test)."
    )
    consent = models.ForeignKey(
        "privacy.ConsentRecord",
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The seeker's yes to WhatsApp messages about matching homes.",
    )
    created_at = models.DateTimeField(default=timezone.now)
    stopped_at = models.DateTimeField(null=True, blank=True)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "public_id": INTERNAL,
        "user": PERSONAL,
        "query": PERSONAL,
        "listing_type": PERSONAL,
        "bhk": PERSONAL,
        "max_amount": PERSONAL,
        "max_deposit": PERSONAL,
        "tenant_type": PERSONAL,
        "locality": PERSONAL,
        "work_place": PERSONAL,
        "consent": INTERNAL,
        "created_at": PERSONAL,
        "stopped_at": PERSONAL,
    }

    class Meta:
        verbose_name = "saved search (Tell me when one comes)"
        verbose_name_plural = "saved searches (Tell me when one comes)"
        constraints = (
            models.UniqueConstraint(
                fields=("user", "query"),
                condition=Q(stopped_at__isnull=True),
                name="saved_search_once_per_person",
            ),
        )

    def __str__(self) -> str:
        return f"Saved search {self.public_id}"

    @property
    def is_active(self) -> bool:
        return self.stopped_at is None
