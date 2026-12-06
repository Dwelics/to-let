"""The demo's background jobs (ADR-0010 D-57). Nothing runs unless demo mode is on.

- demo.clip: draw one demo home's walkthrough clip (~20 s), queued by seed_demo so the site
  starts at once with the photos and gets the videos a minute later.
- demo.keep_fresh: every day, the demo homes' owners say "still free" again, so a demo left
  running for weeks still shows its homes (real homes hide after 7 days without an answer); and
  the homes visitors posted on the tour come down after 12 hours (seed.tidy_visitor_homes), so
  Watch does not fill with the same sample home.
- demo.sample: draw Post a home's sample walkthrough once (ADR-0011 §4), queued by seed_demo,
  so "Demo: use a sample video" rarely waits.
- demo.city: the homes across Bengaluru and other cities, some for sale (D-68, D-69), queued by
  seed_demo.
"""

from __future__ import annotations

import contextlib
import logging

from django.conf import settings
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

from apps.demo import samples, seed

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


# No queueing lock: every demo start may queue it, and it draws only when the video is missing.
@app.task(name="demo.sample")
def sample() -> bool:
    if not settings.DEMO_MODE:
        return False
    drawn = samples.ensure_walkthrough()
    logger.info("demo: the sample walkthrough %s", "drawn" if drawn else "is there already")
    return drawn


def queue_sample() -> None:
    sample.defer()


# Homes across Bengaluru, some for sale (D-68): drawn by the worker, so the site starts at once
# and they appear a minute later (a demo made before them gets them too).
@app.task(name="demo.city", queueing_lock="demo-city")
def city() -> int:
    if not settings.DEMO_MODE:
        return 0
    made = seed.seed_city(defer_clips=queue_clip)
    logger.info("demo: %s homes across Bengaluru", len(made))
    return len(made)


def queue_city() -> None:
    with contextlib.suppress(AlreadyEnqueued):  # one is waiting already
        city.defer()


# Every day at 02:10 UTC (07:40 in India).
@app.periodic(cron="10 2 * * *", periodic_id="demo-keep-fresh")
@app.task(name="demo.keep_fresh", queueing_lock="demo-keep-fresh")
def keep_fresh(timestamp: int) -> int:
    if not settings.DEMO_MODE:
        return 0
    done = seed.keep_fresh()
    logger.info("demo: %s demo home(s) said still free again", done)
    gone = seed.tidy_visitor_homes()
    logger.info("demo: %s visitor home(s) taken down after the tour", gone)
    return done
