"""Media numbers and rules (ADR-0004). No model imports here.

Numbers marked [E] are estimates: P2-D06 (the capture spec) tunes them with real footage the team
shoots in HSR Layout. Change this file and docs/data-model-v1.md §4.11 together.
"""

from __future__ import annotations

from datetime import timedelta

MIB = 1024 * 1024

# --- What may be uploaded ---------------------------------------------------------------
PHOTO_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
CLIP_CONTENT_TYPES = frozenset({"video/mp4", "video/quicktime", "video/webm", "video/3gpp"})
MAX_PHOTO_BYTES = 25 * MIB  # [E] phone JPEGs are 2-12 MB; a 50 MP shot can reach ~25 MB
MAX_CLIP_BYTES = 300 * MIB  # [E] 3 minutes of phone 1080p (~12 Mbit/s) is ~270 MB
MAX_CLIP_SECONDS = 180  # [E] plan §9.2: 10-30 s per room; R-02/R-03 want a ~2-minute tour
MIN_CLIP_SECONDS = 1.0  # [E]
# Decompression-bomb guards: refuse before decoding. JPEGs decode at a reduced scale (draft),
# so they may be bigger than PNG/WebP, which must decode in full.
MAX_JPEG_PIXELS = 100_000_000  # [E] 108 MP phone modes are refused ("use the normal mode")
MAX_OTHER_PIXELS = 40_000_000  # [E]
MAX_VIDEO_FRAME_PIXELS = 7680 * 4320  # 8K, the largest a phone records
MAX_MEDIA_PER_LISTING = 60  # [E] abuse guard

# --- Voice notes (P3-I14): our teammate's own words, recorded in the phone's browser -------------
# What MediaRecorder makes: WebM/Opus (Chrome, Edge, Firefox), MP4/AAC (Safari), Ogg/Opus (older
# Firefox). The phone sends the type without its codec part ("audio/webm;codecs=opus" -> webm).
VOICE_CONTENT_TYPES = frozenset({"audio/webm", "audio/ogg", "audio/mp4"})
MAX_VOICE_BYTES = 5 * MIB  # [E] 2 minutes: ~0.5 MB at the 32 kbit/s the phone asks for
MAX_VOICE_SECONDS = 120  # [E] the phone stops recording here (static/team/voice.js)
MIN_VOICE_SECONDS = 1.0  # [E] shorter is a tap, not a note
VOICE_BITRATE = "64k"  # [E] the AAC copy reviewers play: mono speech

# --- Timing ---------------------------------------------------------------------------------
UPLOAD_URL_TTL = timedelta(minutes=15)  # the upload must START within this
VIEW_URL_TTL = timedelta(hours=1)  # links for staff/owner screens
# Seekers' links to public copies (P4-I01, ADR-0009): the same link is handed out for
# PUBLIC_LINK_REUSE, so a phone that opens the home again finds the photos in its own cache;
# signed for PUBLIC_LINK_TTL, so a reused link still works for at least an hour.
PUBLIC_LINK_TTL = timedelta(hours=2)  # [E]
PUBLIC_LINK_REUSE = timedelta(hours=1)  # [E]
PUBLIC_LINK_CACHE_CONTROL = "private, max-age=3600"  # the phone keeps a copy for an hour
ABANDONED_AFTER = timedelta(hours=24)  # never-finished uploads and failed items are deleted
STUCK_PROCESSING_AFTER = timedelta(hours=1)  # a crashed worker's item is tried again
MAX_PROCESSING_ATTEMPTS = 3  # then it fails with "processing_error"
PROBE_TIMEOUT_SECONDS = 60
TRANSCODE_TIMEOUT_SECONDS = 600

# --- Public copies (plan §13.12: a card image under 150 KB) ---------------------------------
# The small copy is what a phone shows (cards, the home page's photo strip, P4-I01): a 360 px
# phone at 2x needs ~660 px. Was 480 until P4-I01 (ADR-0009 §2.4); older items keep 480.
THUMB_LONG_SIDE = 720  # [E] cards and phones; ~40-80 KB for a phone photo (plan §13.12)
DISPLAY_LONG_SIDE = 1600  # [E] detail page
THUMB_WEBP_QUALITY = 72  # [E]
DISPLAY_WEBP_QUALITY = 80  # [E]

# --- Video copies (plan §9.3: 720p H.264, about 2-3 Mbit/s) ---------------------------------
VIDEO_SHORT_SIDE = 720
VIDEO_CRF = 24  # [E] quality target; the max rate below caps busy scenes
VIDEO_MAX_RATE = "2500k"
VIDEO_BUFFER_SIZE = "5000k"
VIDEO_MAX_FPS = 30
VIDEO_PRESET = "superfast"  # a posted home ready in seconds (D-68); ~15% bigger than veryfast

# --- Quality signals: flags for the reviewer, never an automatic rejection (plan §9.4) ------
QUALITY_LONG_SIDE = 640  # scores are measured on a copy this big, so they don't depend on size
BLUR_MIN = 100.0  # [E] variance of the Laplacian; below = probably blurry or shaky
DARK_MAX = 50.0  # [E] mean brightness 0-255; below = too dark
BRIGHT_MIN = 225.0  # [E] above = washed out
LOW_RESOLUTION_SHORT_SIDE = 480  # [E] shorter side below this = too small to judge the room

# --- Duplicates -------------------------------------------------------------------------------
# pHash bits that may differ for "probably the same picture" (0 = identical). Session 006:
# a resized, re-compressed copy differed by 0 bits; different pictures by 16 or more.
SIMILAR_MAX_DISTANCE = 10  # [E]

# --- Completeness for lifecycle.submit, until P2-D06 sets per-room rules [E] ---------------------
MIN_READY_PHOTOS = 3  # e.g. hall, bedroom, kitchen


def quality_flags(
    *, blur_score: float | None, brightness: float | None, short_side: int | None
) -> list[str]:
    """Plain-word problems a reviewer should look at (empty = nothing noticed)."""
    flags = []
    if blur_score is not None and blur_score < BLUR_MIN:
        flags.append("blurry")
    if brightness is not None and brightness < DARK_MAX:
        flags.append("too_dark")
    if brightness is not None and brightness > BRIGHT_MIN:
        flags.append("too_bright")
    if short_side is not None and short_side < LOW_RESOLUTION_SHORT_SIDE:
        flags.append("low_resolution")
    return flags
