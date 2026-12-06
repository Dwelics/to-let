"""Photos cut from the poster's video (ADR-0011 D-63): one video is enough to post a home.

A person walks through the home recording one video; the home still needs photos (the cards,
the home's page, the duplicate check). We take FRAMES moments spread over the video, try a
few frames around each and keep the sharpest, and add them as ordinary photos through the
media pipeline (so they get the same fingerprints, checks and public copies as any photo).
"""

from __future__ import annotations

import logging
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

from apps.core import storage
from apps.media import images, pipeline, rules, video
from apps.media.errors import MediaError, MediaRejectedError
from apps.media.models import MediaKind, MediaStatus, Room
from apps.posting.models import Post

logger = logging.getLogger(__name__)

FRAMES = 6  # [E] photos from one video
TRIES = 3  # [E] frames tried around each moment; the sharpest is kept
SPREAD = 0.6  # [E] seconds between the tries
# [E] frames cut at the same time: a small server has 2-4 cores; each ffmpeg uses one.
PARALLEL = max(2, min(4, os.cpu_count() or 2))


def photos_from_video(post: Post) -> int:
    """Add photos from the post's video, once. Returns how many were added."""
    listing = post.listing
    photos = listing.media.filter(kind=MediaKind.PHOTO).exclude(status=MediaStatus.FAILED)
    if photos.count() >= rules.MIN_READY_PHOTOS:
        return 0
    clip = listing.media.ready().filter(kind=MediaKind.CLIP).order_by("position", "pk").first()
    if clip is None or not clip.duration_seconds:
        return 0
    added = 0
    with tempfile.TemporaryDirectory(prefix="tolet-frames-") as folder:
        source = Path(folder) / "clip.mp4"
        with source.open("wb") as file:
            storage.download(clip.variant_key("clip.mp4"), file, max_bytes=rules.MAX_CLIP_BYTES)
        duration = float(clip.duration_seconds)
        tries = [(n, k, _moment(n, k, duration)) for n in range(FRAMES) for k in range(TRIES)]
        # The frames are cut side by side (ffmpeg and the sharpness score run outside Python's
        # lock): about 3 times faster than one after another (D-68).
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            scored = list(pool.map(lambda job: _frame(source, Path(folder), *job), tries))
        for n in range(FRAMES):
            found = [row for row in scored if row is not None and row[0] == n]
            if not found:
                continue
            best = max(found, key=lambda row: row[1])[2]
            try:
                _add(post, best)
            except MediaError, MediaRejectedError:
                logger.warning("posting: a frame of post %s was refused", post.pk)
                continue
            added += 1
    return added


def _moment(n: int, k: int, duration: float) -> float:
    moment = duration * (n + 0.5) / FRAMES
    return min(max(moment + (k - TRIES // 2) * SPREAD, 0.0), max(duration - 0.1, 0.0))


def _frame(source: Path, folder: Path, n: int, k: int, at: float):
    """(n, sharpness, JPEG bytes) of one frame, or None when ffmpeg can't cut it."""
    frame = folder / f"f{n}-{k}.png"
    try:
        video.still_frame(source, frame, at_seconds=at)
        still = images.open_photo(frame)
    except MediaRejectedError:
        return None
    score = images.analyse(still.image).blur_score
    out = BytesIO()
    still.image.convert("RGB").save(out, "JPEG", quality=88, optimize=True)
    return n, score, out.getvalue()


def _add(post: Post, jpeg: bytes) -> None:
    media, _ticket = pipeline.start_upload(
        post.listing,
        by=post.poster,
        kind=MediaKind.PHOTO,
        content_type="image/jpeg",
        size_bytes=len(jpeg),
        room=Room.OTHER,
    )
    storage.upload(media.original_key, jpeg, content_type="image/jpeg")
    pipeline.finish_upload(media, by=post.poster)  # a photo is processed at once
