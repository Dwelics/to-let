"""Background jobs of the media pipeline (task P3-I08). Cron times are in UTC.

Photos and voice notes are processed when their upload finishes; clips wait for this job
(ffmpeg takes seconds to minutes). It also deletes uploads abandoned for a day (ADR-0004).
"""

from __future__ import annotations

import logging

from procrastinate.contrib.django import app

from apps.media import pipeline
from apps.media.models import MediaStatus

logger = logging.getLogger(__name__)

PER_RUN = 20  # [E] a run stays short; the next minute takes the rest


# Every minute; `lock` = never two runs at once (a long clip), `queueing_lock` = one waiting.
@app.periodic(cron="* * * * *", periodic_id="process-media")
@app.task(name="media.process_media", lock="process-media", queueing_lock="process-media")
def process_media(timestamp: int) -> dict:
    outcome = pipeline.process_pending(limit=PER_RUN)
    counts = {
        "ready": outcome[MediaStatus.READY],
        "failed": outcome[MediaStatus.FAILED],
        "retry": outcome[MediaStatus.UPLOADED],
        "purged": pipeline.purge_abandoned(),
    }
    if any(counts.values()):
        logger.info("media: %s", counts)
    return counts
