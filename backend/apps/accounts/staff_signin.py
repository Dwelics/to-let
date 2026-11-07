"""One guess limit for every staff sign-in page (task P3-I19, ADR-0003 §2.10).

Staff sign in with a name and a password on three pages: the team app (/team/, P3-I10), the
review screen (/review/, P3-I11) and the back office (the Django admin at DJANGO_ADMIN_URL,
P3-I07). The same password works on all three, so they share one guess limit:
- per name: 10 wrong passwords in a row, each within an hour of the one before, lock the name
  for an hour on every page, and even the right password waits. A right password before that
  starts the count again. The count is kept in the cache under a keyed hash of the name, never
  the name itself (people sometimes type their password into the name box);
- per address: 30 tries an hour from one address, all pages together (the "staff_signin"
  rate; the back office's form asks the same throttle as the two APIs).

The name check sits in the authentication backend (GuardedModelBackend, the only entry in
settings.AUTHENTICATION_BACKENDS), so every page that checks a staff password through
django.contrib.auth.authenticate() has it, a page added later too. The pages ask is_locked()
first only to give the plain answer (copy deck `error.signin_locked`) instead of "wrong
password".

The lock is logged with a short fingerprint of the name (never the name) and, when the name is
an account's, audited on that account (`staff_signin.locked`, the count only).
"""

from __future__ import annotations

import logging
import unicodedata
from typing import ClassVar

from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from rest_framework import exceptions

from apps.accounts.throttles import IpRateThrottle
from apps.core import audit
from apps.core.crypto import pii_hash

logger = logging.getLogger(__name__)

FAILURES_PER_NAME = 10
LOCK_SECONDS = 3600  # how long a locked name waits, and how long one wrong password counts

# The back office shows these in English (the team and review screens show the copy deck's
# words in the reader's language; a test keeps them equal to the deck's English).
LOCKED_WORDS = (  # copy deck error.signin_locked
    "Too many wrong passwords. For your safety, this name is locked for one hour. "
    "Then try again, or ask the team admin."
)
ADDRESS_WORDS = (  # the back office only: the per-address limit
    "Too many sign-in tries from this address. Please wait up to an hour and try again."
)


def _key(username: str) -> str:
    # Case and look-alike forms of one name share a count (the admin's form applies NFKC too).
    name = unicodedata.normalize("NFKC", username).strip().casefold()
    return "staff-signin-fail:" + pii_hash(name)


def is_locked(username: str) -> bool:
    return cache.get(_key(username), 0) >= FAILURES_PER_NAME


def count_failure(username: str) -> int:
    """One more wrong password for this name. Returns the count so far."""
    key = _key(username)
    cache.add(key, 0, LOCK_SECONDS)
    try:
        count = cache.incr(key)
    except ValueError:  # it expired between add() and incr()
        cache.set(key, 1, LOCK_SECONDS)
        count = 1
    # The database and file caches (one of them may be the shared cache at deploy, P4-L01)
    # give the value the default time limit again on incr(): set the hour again, so the count
    # and the lock last an hour after the last wrong password on every cache.
    cache.touch(key, LOCK_SECONDS)
    if count == FAILURES_PER_NAME:
        _record_lock(username, key)
    return count


def clear(username: str) -> None:
    cache.delete(_key(username))


def _record_lock(username: str, key: str) -> None:
    fingerprint = key.rsplit(":", 1)[1][:12]  # a keyed hash: it can't be turned back into a name
    logger.warning(
        "Staff sign-in name %s locked for an hour after %s wrong passwords in a row",
        fingerprint,
        FAILURES_PER_NAME,
    )
    users = get_user_model().objects.filter(
        username__iexact=unicodedata.normalize("NFKC", username).strip()
    )
    for user in users:
        audit.record(
            actor=None,
            action="staff_signin.locked",
            target=user,
            changes={"failures": FAILURES_PER_NAME},
        )


class GuardedModelBackend(ModelBackend):
    """Django's own password check, plus the name lock (the only authentication backend)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(get_user_model().USERNAME_FIELD)
        if username is None or password is None:
            return None
        if is_locked(username):
            raise PermissionDenied  # authenticate() stops here: even the right password waits
        user = super().authenticate(request, username=username, password=password)
        if user is None:
            count_failure(username)
        else:
            clear(username)
        return user


class StaffSignInThrottle(IpRateThrottle):
    """Sign-in tries per address, every staff sign-in page together."""

    scope = "staff_signin"


class SignInLocked(exceptions.Throttled):
    """The API pages' answer for a locked name: 429, Retry-After, error `signin_locked`."""

    default_detail = "This name is locked for an hour after too many wrong passwords."
    default_code = "signin_locked"


class AdminSignInForm(AdminAuthenticationForm):
    """The back office's sign-in form (admin.site.login_form, config/urls.py): the same two
    limits as the team and review pages."""

    error_messages: ClassVar[dict[str, str]] = {
        **AdminAuthenticationForm.error_messages,
        "signin_locked": LOCKED_WORDS,
        "throttled": ADDRESS_WORDS,
    }

    def clean(self):
        if not StaffSignInThrottle().allow_request(self.request, None):
            raise ValidationError(self.error_messages["throttled"], code="throttled")
        username = self.cleaned_data.get("username")
        if username and is_locked(username):
            raise ValidationError(self.error_messages["signin_locked"], code="signin_locked")
        return super().clean()
