"""Ops console models: verification records (the evidence ladder) and the review queue."""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.pii import INTERNAL, PERSONAL, PrivacyClass
from apps.listings.models import Listing, VerificationLevel

# The levels a check can reach (plan §9.5). Provisional until P2-D04 (trust labels).
CHECK_LEVELS = [(value, label) for value, label in VerificationLevel.choices if value != "none"]


class VerificationResult(models.TextChoices):
    PASSED = "passed", "Passed"
    FAILED = "failed", "Failed"
    INCONCLUSIVE = "inconclusive", "Not sure yet"


class DocumentType(models.TextChoices):
    """Ownership evidence seen at L2. Provisional until P1-R06 / P2-D04. We never keep the
    document itself (plan §9.10): only its type and the last 4 characters of its number."""

    E_KHATA = "e_khata", "e-Khata / Khata certificate"
    PROPERTY_TAX = "property_tax", "Property-tax receipt"
    ELECTRICITY_BILL = "electricity_bill", "BESCOM electricity bill"
    SALE_DEED = "sale_deed", "Sale deed"
    OTHER = "other", "Other"


class VerificationRecord(models.Model):
    """One check on the evidence ladder (plan §9.5): L1 call-back to the owner, L2 ownership
    document, L3 visit by our team.

    Append-only: a database trigger refuses UPDATE and DELETE (migration ops/0001). Written only
    by apps/ops/verification.py, which also keeps `Listing.verification_level` in step.
    """

    listing = models.ForeignKey(
        Listing,
        on_delete=models.PROTECT,
        related_name="verifications",
        db_index=False,  # covered by verification_listing_idx (listing, checked_at)
    )
    level = models.CharField(max_length=30, choices=CHECK_LEVELS)
    result = models.CharField(max_length=15, choices=VerificationResult.choices)
    document_type = models.CharField(
        max_length=20, choices=DocumentType.choices, blank=True, help_text="L2 only."
    )
    document_last4 = models.CharField(
        max_length=4,
        blank=True,
        help_text="L2 only: the last 4 characters of the document number, to recognise it again.",
    )
    note = models.CharField(max_length=300, blank=True)
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    checked_at = models.DateTimeField(default=timezone.now)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "listing": INTERNAL,
        "level": INTERNAL,
        "result": INTERNAL,
        "document_type": INTERNAL,
        "document_last4": PERSONAL,
        "note": PERSONAL,
        "checked_by": INTERNAL,
        "checked_at": INTERNAL,
    }

    class Meta:
        indexes = (models.Index(fields=["listing", "checked_at"], name="verification_listing_idx"),)
        constraints = (
            models.CheckConstraint(
                condition=Q(level=VerificationLevel.DOCUMENT_CHECKED)
                | Q(document_type="", document_last4=""),
                name="verification_document_only_at_l2",
            ),
            models.CheckConstraint(
                condition=~Q(level=VerificationLevel.DOCUMENT_CHECKED, result="passed")
                | ~Q(document_type=""),
                name="verification_l2_pass_names_document",
            ),
        )

    def __str__(self) -> str:
        return f"{self.get_level_display()}: {self.get_result_display()}"


class ReviewQueueListing(Listing):
    """The review queue in the console: listings waiting for a reviewer (apps/ops/admin.py).
    A proxy: the same table and fields as Listing (no table of its own)."""

    class Meta:
        proxy = True
        verbose_name = "listing waiting for review"
        verbose_name_plural = "review queue"


class PilotNumbers(Listing):
    """The pilot's numbers page in the console (P4-I10, plan M12; apps/ops/numbers.py). A proxy
    with no rows of its own: its "list" page draws the numbers."""

    class Meta:
        proxy = True
        verbose_name = "pilot numbers"
        verbose_name_plural = "pilot numbers"
