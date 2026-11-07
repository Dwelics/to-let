"""Background jobs of the accounts app (task P3-I08). Cron times are in UTC."""

from __future__ import annotations

import logging

from procrastinate.contrib.django import app

from apps.accounts.retention import purge_auth_records, purge_idle_login_counts

logger = logging.getLogger(__name__)


# Daily at 21:45 UTC (03:15 in India).
@app.periodic(cron="45 21 * * *", periodic_id="purge-auth-records")
@app.task(name="accounts.purge_auth_records", queueing_lock="purge-auth-records")
def purge_auth_records_job(timestamp: int) -> dict:
    codes, sessions = purge_auth_records()
    counts = purge_idle_login_counts()
    logger.info(
        "accounts: deleted %s login codes, %s ended app sessions, %s idle wrong-code counts",
        codes,
        sessions,
        counts,
    )
    return {"codes": codes, "sessions": sessions, "login_counts": counts}
