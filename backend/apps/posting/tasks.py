"""The posting timer (ADR-0011). Cron times are in UTC.

Every minute: posts whose video is ready move on (photos from the video, the automatic checks,
shown or sent to a person); owners who haven't answered about a shared home get one reminder
after 2 days, and the home is closed after 7 (apps/posting/service.run_timers).

At once (D-68): a post moves on in its own job the moment it is sent, and again the moment its
video is ready (posting.advance), so a home is checked in seconds; the minute timer is the net.
"""

from __future__ import annotations

import logging

from procrastinate.contrib.django import app

from apps.posting import service
from apps.posting.models import Post

logger = logging.getLogger(__name__)


# Every minute; `lock` = never two runs at once (photos from a video take seconds).
@app.periodic(cron="* * * * *", periodic_id="posting-timers")
@app.task(name="posting.timers", lock="posting-timers", queueing_lock="posting-timers")
def posting_timers(timestamp: int) -> dict:
    counts = service.run_timers()
    if any(counts.values()):
        logger.info("posting: %s", counts)
    return counts


@app.task(name="posting.advance", queueing_lock="posting-advance")
def advance(post_id: int) -> str:
    post = Post.objects.filter(pk=post_id).first()
    return "nothing" if post is None else service.advance_safely(post)


def queue_advance(post_id: int) -> None:
    advance.configure(queueing_lock=f"posting-advance-{post_id}").defer(post_id=post_id)
