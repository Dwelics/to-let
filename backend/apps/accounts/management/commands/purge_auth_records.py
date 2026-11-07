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
    purge_idle_login_counts,
)


class Command(BaseCommand):
    help = (
        "Delete login codes older than a day, app sessions that ended 30+ days ago and "
        "wrong-code counts idle for 90 days."
    )

    def handle(self, *args, **options) -> None:
        codes, sessions = purge_auth_records()
        counts = purge_idle_login_counts()
        self.stdout.write(
            f"Deleted {codes} login codes, {sessions} ended app sessions and "
            f"{counts} idle wrong-code counts."
        )
