"""Record a verification check; keep `Listing.verification_level` in step (plan §9.5).

The ONLY code that writes VerificationRecord rows or changes `Listing.verification_level`.
The level is the highest level with a PASSED check. A failed check never lowers it by itself:
it is a signal for the reviewer to act (request a correction, reject or remove), and it is in
the listing's history. Provisional until P2-D04 (trust labels).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.accounts.models import User
from apps.core import audit
from apps.listings.models import CLOSED_PUBLICATION_STATES, Listing, VerificationLevel
from apps.ops.models import VerificationRecord, VerificationResult

# Lowest to highest (plan §9.5).
LADDER = (
    VerificationLevel.NONE,
    VerificationLevel.OWNER_CALLBACK,
    VerificationLevel.DOCUMENT_CHECKED,
    VerificationLevel.FIELD_VISIT,
)
PERMISSION = "ops.add_verificationrecord"


class VerificationError(Exception):
    """The check can't be recorded. Nothing was saved."""

    def __init__(self, message: str, *, code: str):
        super().__init__(message)
        self.code = code


def record(
    listing: Listing,
    *,
    by: User,
    level: str,
    result: str,
    note: str = "",
    document_type: str = "",
    document_last4: str = "",
) -> VerificationRecord:
    """Save one check by staff member `by` and update the listing's level. Audited."""
    if not (by.is_active and by.is_staff and by.has_perm(PERMISSION)):
        raise VerificationError("Your staff role can't record verification checks.", code="no_role")
    with transaction.atomic():
        listing.refresh_from_db(from_queryset=Listing.objects.select_for_update())
        if listing.publication_state in CLOSED_PUBLICATION_STATES:
            raise VerificationError("This listing is closed.", code="closed")
        check = VerificationRecord(
            listing=listing,
            level=level,
            result=result,
            note=note,
            document_type=document_type,
            document_last4=document_last4,
            checked_by=by,
        )
        try:
            check.full_clean()
        except ValidationError as error:
            raise VerificationError(_plain(error), code="invalid") from error
        check.save()
        old, new = listing.verification_level, highest_passed(listing)
        changes = {}
        if new != old:
            listing.verification_level = new
            listing.save(update_fields=["verification_level", "updated_at"])
            changes = {"verification_level": [old, new]}
        audit.record(
            actor=by,
            action="listing.verify",
            target=listing,
            changes=changes,
            reason=result,
            note=f"{check.get_level_display()}. {note}".strip(),
        )
    return check


def highest_passed(listing: Listing) -> str:
    passed = set(
        listing.verifications.filter(result=VerificationResult.PASSED).values_list(
            "level", flat=True
        )
    )
    return next((level for level in reversed(LADDER) if level in passed), VerificationLevel.NONE)


def _plain(error: ValidationError) -> str:
    messages = error.message_dict if hasattr(error, "error_dict") else {"": error.messages}
    return " ".join(message for items in messages.values() for message in items)
