"""Signals of the media pipeline.

media_ready: an item finished processing and is ready (sender = ListingMedia, media = it).
Post a home listens (apps/posting/apps.py): a sent post whose video was still being made moves
on at once (D-68).
"""

from django.dispatch import Signal

media_ready = Signal()
