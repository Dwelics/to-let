"""The demo's background jobs (ADR-0010 D-57). Nothing runs unless demo mode is on.

- demo.clip: draw one demo home's walkthrough clip (~20 s), queued by seed_demo so the site
  starts at once with the photos and gets the videos a minute later.
- demo.keep_fresh: every day, the demo homes' owners say "still free" again, so a demo left
  running for weeks still shows its homes (real homes hide after 7 days without an answer).
"""

from __future__ import annotations

import logging

from django.conf import settings
from procrastinate.contrib.django import app

from apps.demo import seed

logger = logging.getLogger(__name__)


@app.task(name="demo.clip", queueing_lock="demo-clip")
def clip(listing_id: int) -> bool:
    if not settings.DEMO_MODE:
        return False
    listing = seed.demo_homes().filter(pk=listing_id).first()
    if listing is None:
        return False
    made = seed.add_clip(listing)
    logger.info("demo: clip for home %s %s", listing.public_id, "made" if made else "already there")
    return made is not None


def queue_clip(listing_id: int) -> None:
    clip.configure(queueing_lock=f"demo-clip-{listing_id}").defer(listing_id=listing_id)


# Every day at 02:10 UTC (07:40 in India).
@app.periodic(cron="10 2 * * *", periodic_id="demo-keep-fresh")
@app.task(name="demo.keep_fresh", queueing_lock="demo-keep-fresh")
def keep_fresh(timestamp: int) -> int:
    if not settings.DEMO_MODE:
        return 0
    done = seed.keep_fresh()
    logger.info("demo: %s demo home(s) said still free again", done)
    return done
