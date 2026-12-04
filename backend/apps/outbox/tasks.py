"""Background jobs of the outbox (task P3-I08). Procrastinate's worker runs them
(docker-compose.yml `worker`); cron times are in UTC (India = UTC + 5:30)."""

from __future__ import annotations

import logging

from procrastinate.contrib.django import app

from apps.outbox import service

logger = logging.getLogger(__name__)


# Every minute; `lock` = never two runs at once, `queueing_lock` = at most one waiting.
@app.periodic(cron="* * * * *", periodic_id="outbox-send")
@app.task(name="outbox.send_due", lock="outbox-send", queueing_lock="outbox-send")
def send_due(timestamp: int) -> dict:
    counts = dict(service.send_due())
    if counts:
        logger.info("outbox: %s", counts)
    return counts


# Daily at 21:55 UTC (03:25 in India). Also forgets old replies and which homes a seeker
# heard about (P4-I06, P4-I07).
@app.periodic(cron="55 21 * * *", periodic_id="outbox-purge")
@app.task(name="outbox.purge_finished", queueing_lock="outbox-purge")
def purge_finished(timestamp: int) -> int:
    deleted = service.purge_finished()
    inbound = service.purge_inbound()
    alerted = service.purge_alerted()
    logger.info(
        "outbox: deleted %s finished message(s), %s old repl(ies), %s old alert record(s)",
        deleted,
        inbound,
        alerted,
    )
    return deleted
