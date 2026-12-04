"""Account deletion: self-service, in the app and on the web (Google Play rule; P5-I07).

The user row is anonymised, not deleted, because consent records point to it (PROTECT) and
stay as proof of consent. Everything that identifies the person is erased at once; the
retention table (docs/data-model-v1.md §4.1) allows up to 30 days.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import AppSession, OtpChallenge, User
from apps.core.choices import Language
from apps.core.ids import new_public_id
from apps.listings.models import Lister


class StaffDeletionError(Exception):
    """Staff accounts are removed by an admin, not through self-service deletion."""


def delete_account(user: User) -> None:
    """Erase the person's data and end every login. Cannot be undone."""
    if user.is_staff or user.is_superuser:
        raise StaffDeletionError
    now = timezone.now()
    with transaction.atomic():
        phone_hash = user.phone_hash
        user.username = f"deleted-{new_public_id()}"
        user.phone = None  # PhoneHashMixin clears phone_hash too
        user.first_name = user.last_name = user.email = ""
        user.preferred_language = Language.ENGLISH
        user.last_login = None
        user.is_active = False
        user.deleted_at = now
        # A new password hash also ends every web session of this account.
        user.set_unusable_password()
        user.save()
        user.groups.clear()
        user.user_permissions.clear()

        # Consent records stay as proof, but they stop being active.
        user.consents.active().update(withdrawn_at=now)
        # "Tell me when one comes" (P4-I14): every saved search stops, the work place goes.
        from apps.seeker.contact import stop_all_wishes  # the seeker app depends on this one

        stop_all_wishes(user)
        # Posting homes (ADR-0011 D-65): the number's fingerprint stays only if blocked.
        from apps.posting.service import forget_poster  # the posting app depends on this one

        forget_poster(user)
        # Login history: app sessions, and the login codes sent to this phone.
        AppSession.objects.filter(user=user).delete()
        if phone_hash:
            OtpChallenge.objects.filter(phone_hash=phone_hash).delete()
        # An owner profile keeps its own retention rules (it belongs to listings that the team
        # captured from a To-Let board), but it is no longer linked to this account.
        Lister.objects.filter(user=user).update(user=None)
