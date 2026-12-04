"""Photos cut from the poster's video (ADR-0011 D-63): one video is enough to post a home.

A person walks through the home recording one video; the home still needs photos (the cards,
the home's page, the duplicate check). We take FRAMES moments spread over the video, try a
few frames around each and keep the sharpest, and add them as ordinary photos through the
media pipeline (so they get the same fingerprints, checks and public copies as any photo).
"""

from __future__ import annotations

import logging
import tempfile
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
        for n in range(FRAMES):
            moment = duration * (n + 0.5) / FRAMES
            best = _sharpest(source, Path(folder), n, moment, duration)
            if best is None:
                continue
            try:
                _add(post, best)
            except MediaError, MediaRejectedError:
                logger.warning("posting: a frame of post %s was refused", post.pk)
                continue
            added += 1
    return added


def _sharpest(source: Path, folder: Path, n: int, moment: float, duration: float) -> bytes | None:
    best, best_score = None, -1.0
    for k in range(TRIES):
        at = min(max(moment + (k - TRIES // 2) * SPREAD, 0.0), max(duration - 0.1, 0.0))
        frame = folder / f"f{n}-{k}.png"
        try:
            video.still_frame(source, frame, at_seconds=at)
            still = images.open_photo(frame)
        except MediaRejectedError:
            continue
        score = images.analyse(still.image).blur_score
        if score > best_score:
            out = BytesIO()
            still.image.convert("RGB").save(out, "JPEG", quality=88, optimize=True)
            best, best_score = out.getvalue(), score
    return best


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
