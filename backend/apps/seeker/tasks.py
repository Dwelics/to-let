"""The seeker website's jobs (P4-I07)."""

from __future__ import annotations

import logging

from procrastinate.contrib.django import app

from apps.seeker import alerts

logger = logging.getLogger(__name__)


# Every hour at minute 20: "Tell me when one comes" alerts, at most one a person a day.
@app.periodic(cron="20 * * * *", periodic_id="seeker-alerts")
@app.task(name="seeker.alerts", lock="seeker-alerts", queueing_lock="seeker-alerts")
def seeker_alerts(timestamp: int) -> int:
    sent = alerts.queue_alerts()
    if sent:
        logger.info("alerts: %s person(s) get a message", sent)
    return sent
