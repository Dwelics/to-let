"""Delete login records past their retention period (ADR-0003, data-model-v1 §4).

- Login codes (OtpChallenge): after 1 day, the longest window any login limit looks at.
- App sessions: 30 days after they ended (revoked, or refresh token expired), kept that long
  so a security problem can still be traced.
- Wrong-code counts that are not locked (LoginLock): after 90 days without a wrong code
  (apps/accounts/login_lock.py). Locked ones stay until staff unlock them.

Run daily by the worker (apps/accounts/tasks.py, P3-I08) and by hand with
`manage.py purge_auth_records`.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.db.models import Q
from django.utils import timezone

from apps.accounts import login_lock
from apps.accounts.models import AppSession, OtpChallenge
from apps.accounts.otp_login import WINDOW

OTP_RETENTION = WINDOW
ENDED_SESSION_RETENTION = timedelta(days=30)


def purge_auth_records(now: datetime | None = None) -> tuple[int, int]:
    """Returns (login codes deleted, ended app sessions deleted)."""
    now = now or timezone.now()
    codes, _ = OtpChallenge.objects.filter(created_at__lt=now - OTP_RETENTION).delete()
    cutoff = now - ENDED_SESSION_RETENTION
    sessions, _ = AppSession.objects.filter(
        Q(revoked_at__lt=cutoff) | Q(refresh_expires_at__lt=cutoff)
    ).delete()
    return codes, sessions


def purge_idle_login_counts(now: datetime | None = None) -> int:
    """Wrong-code counts deleted (not locked, no wrong code for 90 days)."""
    return login_lock.purge_idle_counts(now or timezone.now())
