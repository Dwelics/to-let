"""The posting timer (ADR-0011). Cron times are in UTC.

Every minute: posts whose video is ready move on (photos from the video, the automatic checks,
shown or sent to a person); owners who haven't answered about a shared home get one reminder
after 2 days, and the home is closed after 7 (apps/posting/service.run_timers).
"""

from __future__ import annotations

import logging

from procrastinate.contrib.django import app

from apps.posting import service

logger = logging.getLogger(__name__)


# Every minute; `lock` = never two runs at once (photos from a video take seconds).
@app.periodic(cron="* * * * *", periodic_id="posting-timers")
@app.task(name="posting.timers", lock="posting-timers", queueing_lock="posting-timers")
def posting_timers(timestamp: int) -> dict:
    counts = service.run_timers()
    if any(counts.values()):
        logger.info("posting: %s", counts)
    return counts
