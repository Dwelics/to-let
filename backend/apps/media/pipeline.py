"""Media pipeline (P3-I05, ADR-0004): the ONLY code that changes ListingMedia.

    start_upload     a presigned PUT URL for one file (staff, or the listing's owner)
    finish_upload    checks the file arrived; photos and voice notes are processed at once
    process          one item: fingerprints, quality scores, copies (clips and voice notes
                     through ffmpeg)
    process_pending  every waiting item (`manage.py process_media`; a background job in P3-I08)
    purge_abandoned  deletes uploads never finished, and failed items, after a day
    remove           deletes an item and its files (audit-logged)
    similar_media    the same or a near-identical picture on another home (plan §9.4)

Files go straight from the phone or browser to storage; the server never streams an upload.
"""

from __future__ import annotations

import logging
import math
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from django.db import transaction
from django.db.models import BigIntegerField, Count, F, Func, IntegerField, Max, Q, Value
from django.utils import timezone

from apps.accounts.models import User
from apps.core import audit, storage
from apps.listings.models import CLOSED_PUBLICATION_STATES, Listing, PublicationState, Source
from apps.media import audio, hashing, images, rules, video
from apps.media.errors import MediaError, MediaRejectedError
from apps.media.models import (
    PUBLIC_KINDS,
    TEAM_KINDS,
    TEAM_ONLY_KINDS,
    FailureCode,
    ListingMedia,
    MediaKind,
    MediaStatus,
    content_types_for,
    max_bytes_for,
)
from apps.media.signals import media_ready
from apps.privacy.models import ConsentPurpose, ConsentRecord

logger = logging.getLogger(__name__)

STAFF, OWNER, POSTER = "staff", "owner", "poster"
# Who may record the reviewer's spoken note (apps/review/api.py REVIEW).
REVIEW_PERMISSION = "listings.review_listing"
_EARTH_RADIUS_M = 6_371_008.8


@dataclass(frozen=True)
class UploadTicket:
    """What the phone or browser needs for the upload."""

    url: str
    method: str
    headers: dict[str, str]
    expires_in: int


@dataclass(frozen=True)
class _Results:
    sha256: str
    analysis: images.Analysis | None  # None for a voice note (no picture)
    width: int | None
    height: int | None
    duration_seconds: float | None
    captured_at: datetime | None
    gps: tuple[float, float] | None


# --- Who may act ------------------------------------------------------------------------------


def actor_for(listing: Listing, user: User | None) -> str | None:
    """'staff', 'owner' (the user linked to the listing's lister), 'poster' (the tenant or
    neighbour who shared the home, while it is still their draft: ADR-0011), or None."""
    if user is None or not user.is_active:
        return None
    if user.is_staff:
        return STAFF
    if listing.lister_id is not None and listing.lister.user_id == user.pk:
        return OWNER
    if (
        listing.source == Source.SHARED
        and listing.created_by_id == user.pk
        and listing.publication_state == PublicationState.DRAFT
    ):
        return POSTER
    return None


def require_manager(listing: Listing, user: User | None) -> str:
    actor = actor_for(listing, user)
    if actor is None:
        raise MediaError(
            "Only our team or the listing's owner can do this.", code="not_allowed", status=403
        )
    return actor


def _require_team_for(kind: str, actor: str, user: User | None) -> None:
    """The board photo and voice notes are our team's alone to add, finish and remove; the
    reviewer's spoken note (P3-I17) only reviewers'."""
    # A neighbour who shared a home adds the To-Let board's photo too (ADR-0011): our team's
    # proof, never shown to seekers.
    board_by_poster = kind == MediaKind.BOARD_PHOTO and actor == POSTER
    if kind in TEAM_KINDS and actor != STAFF and not board_by_poster:
        raise MediaError("Only our team can do this.", code="not_allowed", status=403)
    if kind == MediaKind.REVIEW_NOTE and not user.has_perm(REVIEW_PERMISSION):
        raise MediaError("Only a reviewer can do this.", code="not_allowed", status=403)


# --- Upload -----------------------------------------------------------------------------------


def start_upload(
    listing: Listing,
    *,
    by: User | None,
    kind: str,
    content_type: str,
    size_bytes: int,
    room: str = "",
    room_number: int | None = None,
) -> tuple[ListingMedia, UploadTicket]:
    actor = require_manager(listing, by)
    if listing.publication_state in CLOSED_PUBLICATION_STATES:
        raise MediaError("This listing is closed.", code="listing_closed", status=409)
    _check_what(kind, room, room_number, actor, by)
    _check_file(kind, content_type, size_bytes)
    if actor == STAFF and kind in PUBLIC_KINDS and not _has_media_consent(listing):
        raise MediaError(
            "Record the owner's consent for photos and videos of the home first.",
            code="media_consent_missing",
            status=409,
        )
    with transaction.atomic():
        # Lock the listing so two uploads at once can't pass the limit together.
        Listing.objects.select_for_update().filter(pk=listing.pk).first()
        existing = listing.media.aggregate(count=Count("pk"), last=Max("position"))
        if existing["count"] >= rules.MAX_MEDIA_PER_LISTING:
            raise MediaError(
                f"A listing can have at most {rules.MAX_MEDIA_PER_LISTING} photos and clips.",
                code="too_many_media",
                status=409,
            )
        media = ListingMedia.objects.create(
            listing=listing,
            kind=kind,
            room=room,
            room_number=room_number,
            position=0 if existing["last"] is None else existing["last"] + 1,
            content_type=content_type,
            size_bytes=size_bytes,
            uploaded_by=by,
        )
    url = storage.presigned_upload_url(
        media.original_key,
        content_type=content_type,
        content_length=size_bytes,
        expires=rules.UPLOAD_URL_TTL,
    )
    ticket = UploadTicket(
        url=url,
        method="PUT",
        headers={"Content-Type": content_type},
        expires_in=int(rules.UPLOAD_URL_TTL.total_seconds()),
    )
    return media, ticket


def finish_upload(media: ListingMedia, *, by: User | None) -> ListingMedia:
    """The client says the PUT is done. Safe to call twice (a lost reply on a weak network)."""
    _require_team_for(media.kind, require_manager(media.listing, by), by)
    if media.status != MediaStatus.AWAITING_UPLOAD:
        return media
    size = storage.object_size(media.original_key)
    if size is None:
        raise MediaError(
            "The file has not arrived yet. Upload it, then try again.",
            code="upload_missing",
            status=409,
        )
    with transaction.atomic():
        locked = _locked(media.pk)
        if locked is None or locked.status != MediaStatus.AWAITING_UPLOAD:
            return locked or media
        if size != locked.size_bytes:
            # The signed URL should already refuse this; check anyway (defence in depth).
            code = FailureCode.TOO_LARGE if size > locked.max_bytes else FailureCode.SIZE_MISMATCH
            _set(locked, status=MediaStatus.FAILED, failure_code=code, uploaded_at=timezone.now())
            transaction.on_commit(lambda: storage.delete([locked.original_key]))
            return locked
        _set(locked, status=MediaStatus.UPLOADED, uploaded_at=timezone.now())
    if locked.kind != MediaKind.CLIP:
        # A photo takes well under a second; a 2-minute voice note about one (1.2 s measured in
        # our image, Session 012), and the reviewer can listen at once.
        return process(locked)
    # A clip gets its own background job now (ffmpeg takes seconds): ready in seconds (D-68).
    transaction.on_commit(lambda: _queue_process(locked.pk))
    return locked


def _queue_process(media_id: int) -> None:
    from apps.media import tasks  # the jobs module imports this one

    tasks.queue_process(media_id)


# --- Processing ---------------------------------------------------------------------------------


def process(media: ListingMedia) -> ListingMedia:
    """Process one uploaded item. Returns it in its new state (ready, failed, or back to
    uploaded for another try). Does nothing if someone else is already processing it.
    Raises MediaError "not_found" if the item was removed meanwhile."""
    claimed = _claim(media.pk)
    if claimed is not None:
        _work_on(claimed)
    current = ListingMedia.objects.filter(pk=media.pk).first()
    if current is None:
        raise MediaError("This photo or clip was removed.", code="not_found", status=404)
    return current


def _work_on(claimed: ListingMedia) -> None:
    processors = {
        MediaKind.CLIP: _process_clip,
        MediaKind.VOICE_NOTE: _process_voice,
        MediaKind.REVIEW_NOTE: _process_voice,
    }
    try:
        results = processors.get(claimed.kind, _process_photo)(claimed)
    except MediaRejectedError as rejected:
        _finish(claimed, status=MediaStatus.FAILED, failure_code=rejected.code)
    except Exception:  # a worker boundary (incl. ToolError): log it, try again later
        logger.exception("Processing media %s failed", claimed.public_id)
        _release_after_error(claimed)
    else:
        _finish(claimed, status=MediaStatus.READY, failure_code="", **_ready_fields(results))
        media_ready.send(sender=ListingMedia, media=claimed)


def _ready_fields(results: _Results) -> dict:
    fields = {
        "sha256": results.sha256,
        "width": results.width,
        "height": results.height,
        "duration_seconds": results.duration_seconds,
        "captured_at": results.captured_at,
        "capture_gps": _gps_text(results.gps),
    }
    if results.analysis is not None:  # a picture: its fingerprint and quality scores
        fields["phash"] = hashing.to_signed(results.analysis.phash)
        fields["blur_score"] = results.analysis.blur_score
        fields["brightness"] = results.analysis.brightness
    return fields


def process_pending(*, limit: int | None = None) -> Counter:
    """Process every waiting item, oldest first. Returns how many ended in each status."""
    now = timezone.now()
    waiting = (
        ListingMedia.objects.filter(_claimable(now))
        .order_by("created_at", "pk")
        .values_list("pk", flat=True)
    )
    outcome: Counter = Counter()
    for pk in list(waiting[:limit] if limit else waiting):
        media = ListingMedia.objects.filter(pk=pk).first()
        if media is None:
            continue
        try:
            outcome[process(media).status] += 1
        except MediaError:  # removed while we worked on it
            continue
    return outcome


def purge_abandoned() -> int:
    """Delete uploads never finished, and failed items, older than ABANDONED_AFTER."""
    cutoff = timezone.now() - rules.ABANDONED_AFTER
    stale = ListingMedia.objects.filter(
        Q(status=MediaStatus.AWAITING_UPLOAD, created_at__lt=cutoff)
        | Q(status=MediaStatus.FAILED, updated_at__lt=cutoff)
    )
    count = 0
    for media in stale.iterator():
        keys = media.storage_keys()
        media.delete()
        storage.delete(keys)
        count += 1
    return count


def _process_photo(media: ListingMedia) -> _Results:
    with tempfile.TemporaryDirectory(prefix="tolet-media-") as folder:
        original = Path(folder) / "original"
        sha256 = _download(media, original)
        still = images.open_photo(original)
        analysis = images.analyse(still.image)
        _upload_stills(media, still)
    return _Results(
        sha256=sha256,
        analysis=analysis,
        width=still.width,
        height=still.height,
        duration_seconds=None,
        captured_at=still.captured_at,
        gps=still.gps,
    )


def _process_clip(media: ListingMedia) -> _Results:
    with tempfile.TemporaryDirectory(prefix="tolet-media-") as folder:
        original, copy = Path(folder) / "original", Path(folder) / "clip.mp4"
        sha256 = _download(media, original)
        container = video.sniff_container(original)
        info = video.probe(original, container)
        if info.duration is not None:
            _check_clip_duration(info.duration)
        video.transcode(original, container, copy)
        duration = video.probe(copy, video.MOV).duration
        if duration is None:
            raise MediaRejectedError(FailureCode.CORRUPT)
        _check_clip_duration(duration)
        frame = Path(folder) / "frame.png"
        video.still_frame(copy, frame, at_seconds=min(1.0, duration / 2))
        still = images.open_photo(frame)
        analysis = images.analyse(still.image)
        _upload_stills(media, still)
        with copy.open("rb") as body:
            storage.upload(media.variant_key("clip.mp4"), body, content_type="video/mp4")
    return _Results(
        sha256=sha256,
        analysis=analysis,
        width=info.width,
        height=info.height,
        duration_seconds=round(duration, 2),
        captured_at=info.captured_at,
        gps=info.gps,
    )


def _process_voice(media: ListingMedia) -> _Results:
    """A voice note: the AAC copy reviewers play (apps/media/audio.py). No picture, no camera
    facts: MediaRecorder writes no place or time into the file."""
    with tempfile.TemporaryDirectory(prefix="tolet-media-") as folder:
        original, copy = Path(folder) / "original", Path(folder) / "voice.m4a"
        sha256 = _download(media, original)
        container = audio.sniff_container(original)
        duration = audio.probe(original, container)
        if duration is not None:
            _check_voice_duration(duration)
        audio.transcode(original, container, copy)
        duration = audio.probe(copy, audio.MOV)
        if duration is None:
            raise MediaRejectedError(FailureCode.CORRUPT)
        _check_voice_duration(duration)
        with copy.open("rb") as body:
            storage.upload(media.variant_key("voice.m4a"), body, content_type="audio/mp4")
    return _Results(
        sha256=sha256,
        analysis=None,
        width=None,
        height=None,
        duration_seconds=round(duration, 2),
        captured_at=None,
        gps=None,
    )


def _check_clip_duration(seconds: float) -> None:
    # The copy is cut at MAX + 1 s, so a longer original shows up here as well.
    _check_duration(seconds, longest=rules.MAX_CLIP_SECONDS + 0.5, shortest=rules.MIN_CLIP_SECONDS)


def _check_voice_duration(seconds: float) -> None:
    # The copy is cut at MAX + 2 s (the phone stops at MAX by its own clock, which may run a
    # little behind the recording), so a longer original shows up here as well.
    longest = rules.MAX_VOICE_SECONDS + 1.5
    _check_duration(seconds, longest=longest, shortest=rules.MIN_VOICE_SECONDS)


def _check_duration(seconds: float, *, longest: float, shortest: float) -> None:
    if seconds > longest:
        raise MediaRejectedError(FailureCode.TOO_LONG)
    if seconds < shortest:
        raise MediaRejectedError(FailureCode.TOO_SHORT)


def _download(media: ListingMedia, path: Path) -> str:
    hasher = hashing.new_sha256()
    try:
        with path.open("wb") as file:
            storage.download(media.original_key, file, max_bytes=media.max_bytes, hasher=hasher)
    except storage.ObjectTooLargeError as exc:
        raise MediaRejectedError(FailureCode.TOO_LARGE) from exc
    return hasher.hexdigest()


def _upload_stills(media: ListingMedia, still: images.Still) -> None:
    copies = {
        "thumb.webp": images.webp_copy(
            still, long_side=rules.THUMB_LONG_SIDE, quality=rules.THUMB_WEBP_QUALITY
        ),
        "display.webp": images.webp_copy(
            still, long_side=rules.DISPLAY_LONG_SIDE, quality=rules.DISPLAY_WEBP_QUALITY
        ),
    }
    for name, data in copies.items():
        storage.upload(media.variant_key(name), data, content_type="image/webp")


# --- Remove, views, signals ---------------------------------------------------------------------


def remove(media: ListingMedia, *, by: User | None) -> None:
    """Delete an item and its files. The listing's audit log keeps a line about it."""
    _require_team_for(media.kind, require_manager(media.listing, by), by)
    keys = media.storage_keys()
    with transaction.atomic():
        audit.record(
            actor=by,
            action="media.remove",
            target=media.listing,
            changes={"media": [f"{media.kind}:{media.room or '-'}:{media.public_id}", None]},
        )
        media.delete()
        transaction.on_commit(lambda: storage.delete(keys))


def media_for(listing: Listing, user: User | None):
    """The listing's items this person may see on their screens, in display order: all of them
    for our team; the owner's app never sees our team's voice notes."""
    actor = require_manager(listing, user)
    items = listing.media.order_by("position", "pk")
    return items if actor == STAFF else items.exclude(kind__in=TEAM_ONLY_KINDS)


def view_urls(media: ListingMedia) -> dict[str, str]:
    """Short-lived links to the copies of a ready item: thumb, display (+ clip), or the voice
    note's sound (voice)."""
    if media.status != MediaStatus.READY:
        return {}
    return {
        name.split(".")[0]: storage.presigned_download_url(
            media.variant_key(name), expires=rules.VIEW_URL_TTL
        )
        for name in media.variant_names
    }


def view_url(
    media: ListingMedia,
    copy: str,
    *,
    cache_control: str | None = None,
    expires: timedelta = rules.VIEW_URL_TTL,
) -> str | None:
    """A short-lived link to ONE copy of a ready item ("thumb", "display", "clip" or "voice"),
    or None (not ready yet, or its kind has no such copy). The team's phone gets only the small
    picture or the sound this way (apps/capture/service.py media_links, P3-I18); the seeker's
    home page its public copies (apps/seeker/page.py, P4-I01)."""
    names = {name.split(".")[0]: name for name in media.variant_names}
    if media.status != MediaStatus.READY or copy not in names:
        return None
    return storage.presigned_download_url(
        media.variant_key(names[copy]), expires=expires, cache_control=cache_control
    )


def original_url(media: ListingMedia) -> str:
    """Staff only (review evidence): the file as uploaded, with all its metadata."""
    return storage.presigned_download_url(media.original_key, expires=rules.VIEW_URL_TTL)


def similar_media(media: ListingMedia, *, max_distance: int = rules.SIMILAR_MAX_DISTANCE):
    """Ready items on OTHER homes with the same file or a near-identical picture, closest
    first (`distance` = differing pHash bits). A signal for review, never proof."""
    if media.phash is None:
        return ListingMedia.objects.none()
    distance = _BitCount(F("phash").bitxor(Value(media.phash, output_field=BigIntegerField())))
    return (
        ListingMedia.objects.ready()
        .exclude(listing__home_id=media.listing.home_id)
        .annotate(distance=distance)
        .filter(Q(sha256=media.sha256) | Q(distance__lte=max_distance))
        .order_by("distance", "pk")
    )


def capture_distance_m(media: ListingMedia) -> float | None:
    """Metres between the camera's GPS point and the home's map pin (plan §9.2 step 6: more
    than ~150 m is worth a look). GPS can be faked, so this is a signal, never proof."""
    point, pin = media.capture_point, media.listing.home.location
    if point is None or pin is None:
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (point[0], point[1], pin.y, pin.x))
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * _EARTH_RADIUS_M * math.asin(math.sqrt(a))


# --- Helpers ------------------------------------------------------------------------------------


class _BitCount(Func):
    """The number of 1 bits of a 64-bit integer (PostgreSQL 14+ `bit_count`). Applied to
    `a XOR b`, it is the Hamming distance between two pHashes."""

    template = "bit_count((%(expressions)s)::bit(64))"
    output_field = IntegerField()


def _check_what(
    kind: str, room: str, room_number: int | None, actor: str, user: User | None
) -> None:
    if kind not in MediaKind.values:
        raise MediaError(f"{kind!r} is not a media kind.", code="bad_kind")
    if kind in TEAM_KINDS:  # the board photo, a voice note, the reviewer's note
        _require_team_for(kind, actor, user)
        if room or room_number:
            raise MediaError("A board photo or a voice note has no room.", code="bad_room")
    elif not room:
        raise MediaError("Say which room this is.", code="bad_room")


def _check_file(kind: str, content_type: str, size_bytes: int) -> None:
    allowed = content_types_for(kind)
    if content_type not in allowed:
        raise MediaError(f"Use one of: {', '.join(sorted(allowed))}.", code="unsupported_format")
    limit = max_bytes_for(kind)
    if size_bytes <= 0:
        raise MediaError("The file is empty.", code="empty_file")
    if size_bytes > limit:
        raise MediaError(f"The file is larger than {limit // rules.MIB} MB.", code="too_large")


def _has_media_consent(listing: Listing) -> bool:
    if listing.lister_id is None:
        return False
    return (
        ConsentRecord.objects.active()
        .filter(lister_id=listing.lister_id, listing=listing, purpose=ConsentPurpose.MEDIA_CAPTURE)
        .exists()
    )


def _claimable(now: datetime) -> Q:
    stuck_before = now - rules.STUCK_PROCESSING_AFTER
    return Q(status=MediaStatus.UPLOADED) | Q(
        status=MediaStatus.PROCESSING, processing_started_at__lt=stuck_before
    )


def _claim(pk: int) -> ListingMedia | None:
    now = timezone.now()
    with transaction.atomic():
        media = (
            ListingMedia.objects.select_for_update(skip_locked=True)
            .filter(_claimable(now), pk=pk)
            .select_related("listing__home")
            .first()
        )
        if media is None:
            return None
        _set(
            media,
            status=MediaStatus.PROCESSING,
            processing_started_at=now,
            attempts=media.attempts + 1,
        )
    return media


def _finish(claimed: ListingMedia, **fields) -> None:
    with transaction.atomic():
        current = _locked(claimed.pk)
        if current is None:
            # Removed while we were working: delete the copies we just made.
            transaction.on_commit(lambda: storage.delete(claimed.storage_keys()))
            return
        _set(current, processed_at=timezone.now(), **fields)


def _release_after_error(claimed: ListingMedia) -> None:
    with transaction.atomic():
        current = _locked(claimed.pk)
        if current is None:
            return
        if current.attempts >= rules.MAX_PROCESSING_ATTEMPTS:
            _set(
                current,
                status=MediaStatus.FAILED,
                failure_code=FailureCode.PROCESSING_ERROR,
                processed_at=timezone.now(),
            )
        else:
            _set(current, status=MediaStatus.UPLOADED, processing_started_at=None)


def _locked(pk: int) -> ListingMedia | None:
    return ListingMedia.objects.select_for_update().filter(pk=pk).first()


def _set(media: ListingMedia, **fields) -> None:
    for name, value in fields.items():
        setattr(media, name, value)
    media.save(update_fields=[*fields, "updated_at"])


def _gps_text(gps: tuple[float, float] | None) -> str | None:
    return None if gps is None else f"{gps[0]:.6f},{gps[1]:.6f}"
