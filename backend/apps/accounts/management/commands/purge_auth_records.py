"""Delete login records that are past their retention period (ADR-0003, data-model-v1 §4).

- Login codes (OtpChallenge): after 1 day, the longest window any login limit looks at.
- App sessions: 30 days after they ended (revoked, or refresh token expired), kept that long
  so a security problem can still be traced.

Run daily. Until background jobs exist (P3-I08), run it by hand:
    docker compose exec web python manage.py purge_auth_records
"""

from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import AppSession, OtpChallenge
from apps.accounts.otp_login import WINDOW

OTP_RETENTION = WINDOW
ENDED_SESSION_RETENTION = timedelta(days=30)


class Command(BaseCommand):
    help = "Delete login codes older than a day and app sessions that ended 30+ days ago."

    def handle(self, *args, **options) -> None:
        now = timezone.now()
        codes, _ = OtpChallenge.objects.filter(created_at__lt=now - OTP_RETENTION).delete()
        cutoff = now - ENDED_SESSION_RETENTION
        sessions, _ = AppSession.objects.filter(
            Q(revoked_at__lt=cutoff) | Q(refresh_expires_at__lt=cutoff)
        ).delete()
        self.stdout.write(f"Deleted {codes} login codes and {sessions} ended app sessions.")
