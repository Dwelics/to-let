"""Homes posted on the website, and the people who post them (ADR-0011).

Post: one home put on To-Let from the website. The owner posts their own home (Source.OWNER_SELF),
or a tenant moving out or a neighbour who saw a To-Let board shares it (Source.SHARED). A shared
home is never shown before the owner's own yes, sent from the owner's own number (D-62): the
owner writes "YES <code>" to our WhatsApp number, or taps a button on our WhatsApp message, or
says yes on our team's call. The listing itself stays a draft until then; its state machine is
still apps/listings/lifecycle.py.

Contributor: one person's standing as a poster (D-65, D-66): homes shown, strikes for fake
posts, and extra owner numbers earned by sharing homes that went live.
"""

from __future__ import annotations

import secrets
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.pii import INTERNAL, PERSONAL, PrivacyClass

# The owner's code: no 0/O or 1/I, so it reads the same from a phone screen.
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 4


def new_code() -> str:
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))


class Relation(models.TextChoices):
    OWNER = "owner", "The owner"
    TENANT = "tenant", "Lives there now (moving out)"
    NEIGHBOUR = "neighbour", "Neighbour or passer-by (saw a To-Let board)"


class OwnerAnswer(models.TextChoices):
    YES = "yes", "Yes, show it"
    NOT_FREE = "not_free", "Not free now"
    NOT_MINE = "not_mine", "Not my home"
    NO_ANSWER = "no_answer", "No answer in time"


class AnswerVia(models.TextChoices):
    WHATSAPP_TEXT = "whatsapp_text", "The owner wrote to us on WhatsApp"
    WHATSAPP_BUTTON = "whatsapp_button", "The owner tapped our WhatsApp message"
    TEAM_CALL = "team_call", "Our team called the owner"
    TIMER = "timer", "No answer: closed by the timer"


class Post(models.Model):
    listing = models.OneToOneField(
        "listings.Listing", on_delete=models.PROTECT, related_name="post"
    )
    poster = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="posts",
        help_text="Who posted it (signed in with the phone code: every post has a person).",
    )
    relation = models.CharField(max_length=10, choices=Relation.choices)
    created_at = models.DateTimeField(default=timezone.now)
    place_by_phone = models.BooleanField(
        default=False,
        help_text="The map place came from the phone at the home (not chosen from a list).",
    )
    sent_at = models.DateTimeField(
        null=True, blank=True, help_text="When the poster tapped Send (the post is complete)."
    )
    # The owner's yes (shared homes only: an owner's own post needs none).
    code = models.CharField(
        max_length=8,
        unique=True,
        null=True,
        blank=True,
        help_text='What the owner sends back on WhatsApp ("YES K7Q2"). Shared homes only.',
    )
    asked_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)
    owner_answer = models.CharField(max_length=10, choices=OwnerAnswer.choices, blank=True)
    owner_answered_at = models.DateTimeField(null=True, blank=True)
    owner_answered_via = models.CharField(max_length=20, choices=AnswerVia.choices, blank=True)
    # The automatic checks (apps/posting/checks.py) at their last run: problem codes.
    problems = models.JSONField(default=list, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    rewarded = models.BooleanField(
        default=False, help_text="The poster got their extra owner numbers for this home."
    )

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "listing": INTERNAL,
        "poster": PERSONAL,
        "relation": PERSONAL,
        "created_at": INTERNAL,
        "place_by_phone": INTERNAL,
        "sent_at": INTERNAL,
        "code": INTERNAL,
        "asked_at": INTERNAL,
        "reminded_at": INTERNAL,
        "owner_answer": INTERNAL,
        "owner_answered_at": INTERNAL,
        "owner_answered_via": INTERNAL,
        "problems": INTERNAL,
        "checked_at": INTERNAL,
        "rewarded": INTERNAL,
    }

    class Meta:
        ordering = ("-created_at",)
        indexes = (models.Index(fields=["owner_answer", "asked_at"], name="post_waiting_idx"),)

    def __str__(self) -> str:
        return f"{self.get_relation_display()} · {self.listing.public_id}"

    @property
    def shared(self) -> bool:
        return self.relation != Relation.OWNER

    @property
    def waiting_for_owner(self) -> bool:
        return self.shared and self.sent_at is not None and not self.owner_answer


class Standing(models.TextChoices):
    GOOD = "good", "Good"
    CHECKED = "checked", "Every post goes to a person first"
    BLOCKED = "blocked", "May not post"


# Strikes [E]: at CHECKED_AT a person checks every post first; at BLOCKED_AT no more posts.
CHECKED_AT = 2
BLOCKED_AT = 3


class Contributor(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="contributor"
    )
    phone_hash = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
        help_text="Kept after a blocked person deletes the account, so a new account with "
        "the same number stays blocked (ADR-0011 D-65).",
    )
    homes_shown = models.PositiveIntegerField(default=0)
    strikes = models.PositiveSmallIntegerField(default=0)
    standing = models.CharField(max_length=10, choices=Standing.choices, default=Standing.GOOD)
    extra_numbers = models.PositiveIntegerField(
        default=0, help_text="Owner numbers beyond the daily limit, earned by sharing homes."
    )
    note = models.CharField(max_length=300, blank=True, help_text="Staff only: why.")
    updated_at = models.DateTimeField(auto_now=True)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "user": PERSONAL,
        "phone_hash": PERSONAL,
        "homes_shown": INTERNAL,
        "strikes": PERSONAL,
        "standing": PERSONAL,
        "extra_numbers": INTERNAL,
        "note": PERSONAL,
        "updated_at": INTERNAL,
    }

    class Meta:
        verbose_name = "poster"

    def __str__(self) -> str:
        return f"{self.user} · {self.get_standing_display()}"
