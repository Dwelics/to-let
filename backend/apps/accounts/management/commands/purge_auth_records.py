"""Delete login records that are past their retention period (ADR-0003, data-model-v1 §4).

The rules are in apps/accounts/retention.py. The worker runs this daily (P3-I08); by hand:
    docker compose exec web python manage.py purge_auth_records
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.accounts.retention import (  # noqa: F401  (re-exported for older imports)
    ENDED_SESSION_RETENTION,
    OTP_RETENTION,
    purge_auth_records,
)


class Command(BaseCommand):
    help = "Delete login codes older than a day and app sessions that ended 30+ days ago."

    def handle(self, *args, **options) -> None:
        codes, sessions = purge_auth_records()
        self.stdout.write(f"Deleted {codes} login codes and {sessions} ended app sessions.")
