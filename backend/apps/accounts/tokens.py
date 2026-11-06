"""App login tokens (ADR-0003): a short-lived access token plus a rotating refresh token.

- Tokens are random (256 bits) and given to the app once. The database keeps only their
  SHA-256 hashes, so a database leak does not leak working tokens.
- Access token "tla_<random>": sent as `Authorization: Bearer <token>`; valid for 1 hour.
- Refresh token "tlr_<session id>.<random>": swapped for a new pair, and each swap replaces
  it (rotation). The session id inside lets us notice an OLD refresh token coming back: it
  was copied, so the whole session is revoked (RFC 9700 §4.14.2).
- A refresh token unused for 30 days expires; the person then logs in again with a code.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import AppSession, RevokeReason, User
from apps.core.ids import PUBLIC_ID_ALPHABET, PUBLIC_ID_LENGTH

logger = logging.getLogger(__name__)

ACCESS_PREFIX = "tla_"
REFRESH_PREFIX = "tlr_"


class InvalidRefreshTokenError(Exception):
    """The refresh token is malformed, unknown, expired, revoked, or was used before."""


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    access_expires_in: int  # seconds
    refresh_expires_in: int  # seconds

    def as_dict(self) -> dict[str, str | int]:
        return {
            "token_type": "Bearer",
            "access_token": self.access_token,
            "expires_in": self.access_expires_in,
            "refresh_token": self.refresh_token,
            "refresh_expires_in": self.refresh_expires_in,
        }


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(user: User) -> tuple[AppSession, IssuedTokens]:
    """Log the user in on one more device."""
    session = AppSession(user=user)
    issued = _set_new_tokens(session, timezone.now())
    session.save()
    return session, issued


def session_for_access_token(token: str) -> AppSession | None:
    """The live session of this access token, or None (unknown, expired or revoked)."""
    if not token.startswith(ACCESS_PREFIX):
        return None
    return (
        AppSession.objects.select_related("user")
        .filter(
            access_token_hash=token_hash(token),
            revoked_at__isnull=True,
            access_expires_at__gt=timezone.now(),
        )
        .first()
    )


def refresh_session(refresh_token: str) -> IssuedTokens:
    """Swap a refresh token for a new pair. Raises InvalidRefreshTokenError."""
    public_id = _session_id(refresh_token)
    if public_id is None:
        raise InvalidRefreshTokenError
    presented = token_hash(refresh_token)
    now = timezone.now()
    issued = None
    with transaction.atomic():
        session = (
            AppSession.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(public_id=public_id)
            .first()
        )
        if session is not None and _is_live(session, now):
            if presented == session.refresh_token_hash:
                session.previous_refresh_hash = presented
                session.refreshed_at = now
                issued = _set_new_tokens(session, now)
                session.save()
            elif _is_retry(session, presented, now):
                # The app lost our last reply and tried again with the same token.
                issued = _set_new_tokens(session, now)
                session.save()
            else:
                # An old refresh token came back, so someone copied it (RFC 9700 §4.14.2).
                # We can't tell who is who, so the session ends for both.
                session.revoke(RevokeReason.REFRESH_REUSE, now)
                logger.warning("Old refresh token reused: app session %s revoked", public_id)
    # Raised outside the transaction, so a revoke above is saved.
    if issued is None:
        raise InvalidRefreshTokenError
    return issued


def end_session(session: AppSession) -> None:
    """Log out on this device."""
    session.revoke(RevokeReason.LOGOUT)


def _is_live(session: AppSession, now: datetime) -> bool:
    return (
        session.revoked_at is None and session.refresh_expires_at > now and session.user.is_active
    )


def _is_retry(session: AppSession, presented: str, now: datetime) -> bool:
    grace = timedelta(seconds=settings.APP_REFRESH_RETRY_GRACE_SECONDS)
    return (
        presented == session.previous_refresh_hash
        and session.refreshed_at is not None
        and now - session.refreshed_at <= grace
    )


def _set_new_tokens(session: AppSession, now: datetime) -> IssuedTokens:
    access = ACCESS_PREFIX + secrets.token_urlsafe(32)
    refresh = f"{REFRESH_PREFIX}{session.public_id}.{secrets.token_urlsafe(32)}"
    access_ttl = timedelta(seconds=settings.APP_ACCESS_TOKEN_TTL_SECONDS)
    refresh_ttl = timedelta(days=settings.APP_REFRESH_TOKEN_IDLE_DAYS)
    session.access_token_hash = token_hash(access)
    session.access_expires_at = now + access_ttl
    session.refresh_token_hash = token_hash(refresh)
    session.refresh_expires_at = now + refresh_ttl
    return IssuedTokens(
        access_token=access,
        refresh_token=refresh,
        access_expires_in=int(access_ttl.total_seconds()),
        refresh_expires_in=int(refresh_ttl.total_seconds()),
    )


def _session_id(refresh_token: str) -> str | None:
    """The session id inside "tlr_<id>.<random>", or None if the token is malformed."""
    if not refresh_token.startswith(REFRESH_PREFIX):
        return None
    public_id, dot, random_part = refresh_token.removeprefix(REFRESH_PREFIX).partition(".")
    well_formed = (
        dot == "."
        and random_part != ""
        and len(public_id) == PUBLIC_ID_LENGTH
        and set(public_id) <= set(PUBLIC_ID_ALPHABET)
    )
    return public_id if well_formed else None
