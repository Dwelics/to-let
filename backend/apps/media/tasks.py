"""Background jobs of the media pipeline (task P3-I08). Cron times are in UTC.

Photos and voice notes are processed when their upload finishes; a clip gets its own job the
moment its upload finishes (media.process_one, D-68: a posted home is ready in seconds, not
after the next minute), and the minute job below picks up anything left (a worker restart, a
retry). It also deletes uploads abandoned for a day (ADR-0004).
"""

from __future__ import annotations

import logging

from procrastinate.contrib.django import app

from apps.media import pipeline
from apps.media.errors import MediaError
from apps.media.models import ListingMedia, MediaStatus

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


# A clip's own job, queued when its upload finishes (pipeline.finish_upload). One per item.
@app.task(name="media.process_one", queueing_lock="process-one")
def process_one(media_id: int) -> str:
    media = ListingMedia.objects.filter(pk=media_id).first()
    if media is None or media.status != MediaStatus.UPLOADED:
        return "nothing"
    try:
        return pipeline.process(media).status
    except MediaError:  # removed while we worked on it
        return "removed"


def queue_process(media_id: int) -> None:
    process_one.configure(queueing_lock=f"process-one-{media_id}").defer(media_id=media_id)
