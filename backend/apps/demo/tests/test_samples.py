"""Post a home's sample walkthrough (ADR-0011 §4): kept once in our storage; drawn again after
the drawing changed (seed_demo --redraw-clips). TEST DATA ONLY."""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from apps.core import storage
from apps.demo import samples


def test_the_sample_walkthrough_knows_when_it_was_drawn_and_can_be_forgotten(media_bucket):
    storage.upload(samples.WALKTHROUGH_KEY, b"\x00" * 64, content_type="video/mp4")
    before = timezone.now() - timedelta(minutes=5)

    assert samples.drawn_since(before)
    assert not samples.drawn_since(timezone.now() + timedelta(hours=1))
    samples.forget_walkthrough()
    assert storage.object_size(samples.WALKTHROUGH_KEY) is None
    assert storage.object_modified(samples.WALKTHROUGH_KEY) is None
    assert not samples.drawn_since(before)
