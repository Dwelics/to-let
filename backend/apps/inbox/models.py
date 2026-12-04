"""Reports about a home (P4-I08, plan M9) and owners asking us to call (P4-I15, S4).

Report: one person's "what is wrong" about a home seekers may see. "They asked for money first"
pauses the home at once (StateReason.REPORT_MONEY_ASKED, through the lifecycle); every report
waits in the back office with a time it is due (SLA) until our team checks it.

OwnerLead: an owner's "call me about putting my home on To-Let", with their own yes to the
call; the number is encrypted like every phone number here (ADR-0002).
"""

from __future__ import annotations

from datetime import timedelta
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.fields import EncryptedTextField
from apps.core.ids import new_public_id
from apps.core.models import PhoneHashMixin
from apps.core.phone import mask_phone, validate_indian_phone
from apps.core.pii import INTERNAL, PERSONAL, SENSITIVE, PrivacyClass
from apps.listings.models import Listing


class ReportReason(models.TextChoices):
    MONEY = "money", "Asked for money before the home was seen"
    RENTED = "rented", "Already rented"
    WRONG = "wrong", "Price or details are wrong"
    BROKER = "broker", "A broker said they are the owner"
    UNFAIR = "unfair", "Unfair rules (caste, religion...)"
    OTHER = "other", "Something else"


class ReportOutcome(models.TextChoices):
    REMOVED = "removed", "Checked: the home is removed"
    FIXED = "fixed", "Checked: the details are fixed"
    NO_PROBLEM = "no_problem", "Checked: no problem, the home stays"


# How soon our team checks a report [E]: money and a broker posing as the owner first.
DUE_WITHIN = {
    ReportReason.MONEY: timedelta(hours=4),
    ReportReason.BROKER: timedelta(hours=4),
}
DUE_DEFAULT = timedelta(hours=24)


def _due() -> timezone.datetime:
    return timezone.now() + DUE_DEFAULT


class Report(models.Model):
    public_id = models.CharField(max_length=12, unique=True, default=new_public_id, editable=False)
    listing = models.ForeignKey(
        "listings.Listing", on_delete=models.PROTECT, related_name="reports"
    )
    reason = models.CharField(max_length=10, choices=ReportReason.choices)
    note = models.TextField(blank=True, max_length=1000, help_text="What the person wrote.")
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The signed-in seeker who reported, if signed in.",
    )
    paused_home = models.BooleanField(default=False, help_text="This report paused the home.")
    created_at = models.DateTimeField(default=timezone.now)
    due_at = models.DateTimeField(default=_due, help_text="Check it before this time.")
    outcome = models.CharField(max_length=12, choices=ReportOutcome.choices, blank=True)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    handled_at = models.DateTimeField(null=True, blank=True)
    handling_note = models.TextField(blank=True, help_text="Staff only: what we found.")

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "public_id": INTERNAL,
        "listing": INTERNAL,
        "reason": INTERNAL,
        "note": PERSONAL,
        "reporter": PERSONAL,
        "paused_home": INTERNAL,
        "created_at": INTERNAL,
        "due_at": INTERNAL,
        "outcome": INTERNAL,
        "handled_by": INTERNAL,
        "handled_at": INTERNAL,
        "handling_note": INTERNAL,
    }

    class Meta:
        ordering = ("due_at",)
        indexes = (models.Index(fields=["outcome", "due_at"], name="report_queue_idx"),)

    def __str__(self) -> str:
        return f"Report {self.public_id} · {self.get_reason_display()}"

    @property
    def is_open(self) -> bool:
        return not self.outcome

    @property
    def overdue(self) -> bool:
        return self.is_open and self.due_at < timezone.now()


class LeadStatus(models.TextChoices):
    NEW = "new", "To call"
    CALLED = "called", "Called: a visit is planned"
    VISITED = "visited", "Visited: the home is on To-Let"
    NOT_NOW = "not_now", "Not interested now"
    NO_ANSWER = "no_answer", "No answer (try again)"


class OwnerLead(PhoneHashMixin, models.Model):
    """An owner's "call me" from /list-your-home/. One open request per number."""

    public_id = models.CharField(max_length=12, unique=True, default=new_public_id, editable=False)
    name = models.CharField(max_length=80, blank=True)
    phone = EncryptedTextField(plaintext_max_length=20, validators=[validate_indian_phone])
    phone_hash = models.CharField(max_length=64, editable=False, db_index=True)
    locality = models.ForeignKey(
        "listings.Locality", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    listing_type = models.CharField(max_length=10, blank=True)
    bhk = models.CharField(max_length=12, blank=True)
    language = models.CharField(max_length=2, default="en")
    said_yes_at = models.DateTimeField(help_text="When the owner ticked yes to our call.")
    notice_version = models.CharField(max_length=40, help_text="The privacy notice they saw.")
    status = models.CharField(max_length=10, choices=LeadStatus.choices, default=LeadStatus.NEW)
    staff_note = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "public_id": INTERNAL,
        "name": PERSONAL,
        "phone": SENSITIVE,
        "phone_hash": PERSONAL,
        "locality": INTERNAL,
        "listing_type": INTERNAL,
        "bhk": INTERNAL,
        "language": PERSONAL,
        "said_yes_at": PERSONAL,
        "notice_version": INTERNAL,
        "status": INTERNAL,
        "staff_note": PERSONAL,
        "created_at": INTERNAL,
        "updated_at": INTERNAL,
        "handled_by": INTERNAL,
    }

    class Meta:
        ordering = ("created_at",)
        permissions = (("view_ownerlead_phone", "Can see owners' numbers to call them back"),)

    def __str__(self) -> str:
        return f"{self.name or 'Owner'} · {mask_phone(self.phone)}"


class HomeToConfirm(Listing):
    """A shown home whose owner hasn't said "still free" for 5 days (P4-I06): the back office's
    daily list for the teammate who phones the owners until the WhatsApp check runs."""

    class Meta:
        proxy = True
        verbose_name = "home to confirm"
        verbose_name_plural = "homes to confirm"
