"""Photos and video clips of a listing, plus the To-Let board photo (P3-I05, ADR-0004) and our
team's voice notes (P3-I14).

A phone or browser uploads each file straight to object storage with a presigned URL. This model
follows the file: awaiting_upload -> uploaded -> processing -> ready | failed. Only
apps/media/pipeline.py changes it. Field-by-field reference: docs/data-model-v1.md §4.11.

Storage keys come from `public_id`, so no key is stored:
- private/originals/<id>      the file as uploaded: staff only, full metadata (review evidence);
- public/media/<id>/<name>    copies WITHOUT any metadata, for seekers (photos and clips);
- private/derived/<id>/<name> staff only: copies of the To-Let board photo (the board shows the
                              owner's phone number and often the house itself) and of voice
                              notes (our teammate's words about the home, like the typed note).
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Exists, F, OuterRef, Q

from apps.core.fields import EncryptedTextField
from apps.core.ids import new_public_id
from apps.core.models import TimeStampedModel
from apps.core.pii import INTERNAL, PERSONAL, PUBLIC, SENSITIVE, PrivacyClass
from apps.media import rules
from apps.privacy.models import ConsentPurpose, ConsentRecord


class MediaKind(models.TextChoices):
    PHOTO = "photo", "Photo of the home"
    CLIP = "clip", "Video clip of the home"
    BOARD_PHOTO = "board_photo", "To-Let board photo (staff only)"
    VOICE_NOTE = "voice_note", "Voice note from our team (staff only)"
    REVIEW_NOTE = "review_note", "Spoken note from the reviewer, with a Send back (staff only)"


# Kinds a seeker may see. The board photo never: it shows the owner's number (D-19).
PUBLIC_KINDS = (MediaKind.PHOTO, MediaKind.CLIP)
# Kinds only our team adds or removes. They have no room, and they need no media consent from
# the owner: the board is a public sign; a voice note is our teammate's own words, never a
# recording of the owner or of the call (plan Q-06). The reviewer's spoken note (P3-I17) is
# added by reviewers only.
TEAM_KINDS = (MediaKind.BOARD_PHOTO, MediaKind.VOICE_NOTE, MediaKind.REVIEW_NOTE)
# Kinds the owner's app never sees: a voice note is our team's note about the home, private
# like Listing.field_note (D-39); so is the reviewer's note to the teammate.
TEAM_ONLY_KINDS = (MediaKind.VOICE_NOTE, MediaKind.REVIEW_NOTE)
# Sound only (no picture): processed into the same listening copy.
VOICE_KINDS = (MediaKind.VOICE_NOTE, MediaKind.REVIEW_NOTE)
# Kinds with a length (seconds).
RECORDED_KINDS = (MediaKind.CLIP, *VOICE_KINDS)


def content_types_for(kind: str) -> frozenset[str]:
    """The file types a phone may send for this kind (rules.py)."""
    return {
        MediaKind.CLIP: rules.CLIP_CONTENT_TYPES,
        MediaKind.VOICE_NOTE: rules.VOICE_CONTENT_TYPES,
        MediaKind.REVIEW_NOTE: rules.VOICE_CONTENT_TYPES,
    }.get(kind, rules.PHOTO_CONTENT_TYPES)


def max_bytes_for(kind: str) -> int:
    return {
        MediaKind.CLIP: rules.MAX_CLIP_BYTES,
        MediaKind.VOICE_NOTE: rules.MAX_VOICE_BYTES,
        MediaKind.REVIEW_NOTE: rules.MAX_VOICE_BYTES,
    }.get(kind, rules.MAX_PHOTO_BYTES)


class Room(models.TextChoices):
    """The views of plan §9.3 (P2-D06 finalises the per-home checklist)."""

    ENTRANCE = "entrance", "Entrance"
    HALL = "hall", "Hall / living room"
    BEDROOM = "bedroom", "Bedroom"
    KITCHEN = "kitchen", "Kitchen"
    BATHROOM = "bathroom", "Bathroom"
    BALCONY = "balcony", "Balcony"
    UTILITY = "utility", "Utility area"
    WINDOW_VIEW = "window_view", "Window view"
    EXTERIOR = "exterior", "Building from outside"
    APPROACH_ROAD = "approach_road", "Approach road"
    PARKING = "parking", "Parking"
    WATER_SOURCE = "water_source", "Water source / tank"
    POWER_BACKUP = "power_backup", "Power backup"
    LIFT = "lift", "Lift"
    OTHER = "other", "Other"


class MediaStatus(models.TextChoices):
    AWAITING_UPLOAD = "awaiting_upload", "Waiting for the upload"
    UPLOADED = "uploaded", "Uploaded; waiting to be processed"
    PROCESSING = "processing", "Processing"
    READY = "ready", "Ready"
    FAILED = "failed", "Failed"


class FailureCode(models.TextChoices):
    TOO_LARGE = "too_large", "The file is too large"
    SIZE_MISMATCH = "size_mismatch", "The file is not the size that was announced"
    UNSUPPORTED_FORMAT = "unsupported_format", "Not a supported photo or video format"
    CORRUPT = "corrupt", "The file could not be read"
    TOO_MANY_PIXELS = "too_many_pixels", "The picture is too big (use the normal camera mode)"
    TOO_LONG = "too_long", "The clip is too long"
    TOO_SHORT = "too_short", "The clip is too short"
    NO_VIDEO = "no_video", "The file has no video"
    NO_AUDIO = "no_audio", "The file has no sound"
    PROCESSING_ERROR = "processing_error", "Processing failed on our side"


class ListingMediaQuerySet(models.QuerySet):
    def ready(self) -> ListingMediaQuerySet:
        return self.filter(status=MediaStatus.READY)

    def public(self) -> ListingMediaQuerySet:
        """What a seeker may see, in display order: ready photos and clips (never the board),
        and only while the owner allows it: the owner uploaded it, or our team did under the
        owner's active `media_capture` consent for this listing. Withdrawing that consent hides
        the team's photos at once, with nothing to sync (P3-I07)."""
        consent = ConsentRecord.objects.active().filter(
            listing=OuterRef("listing"),
            lister=OuterRef("listing__lister"),
            purpose=ConsentPurpose.MEDIA_CAPTURE,
        )
        by_owner = Q(uploaded_by__isnull=False, uploaded_by=F("listing__lister__user"))
        return (
            self.ready()
            .filter(kind__in=PUBLIC_KINDS)
            .filter(by_owner | Exists(consent))
            .order_by("position", "pk")
        )


class ListingMedia(TimeStampedModel):
    public_id = models.CharField(max_length=12, unique=True, default=new_public_id, editable=False)
    listing = models.ForeignKey(
        "listings.Listing", on_delete=models.PROTECT, related_name="media", db_index=False
    )
    kind = models.CharField(max_length=12, choices=MediaKind.choices)
    room = models.CharField(
        max_length=20,
        choices=Room.choices,
        blank=True,
        help_text="Empty only for the board photo and voice notes.",
    )
    room_number = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(9)],
        help_text="For 'Bedroom 2', 'Bathroom 2'...",
    )
    position = models.PositiveSmallIntegerField(default=0, help_text="Display order.")

    # Processing.
    status = models.CharField(
        max_length=20, choices=MediaStatus.choices, default=MediaStatus.AWAITING_UPLOAD
    )
    failure_code = models.CharField(max_length=30, choices=FailureCode.choices, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    content_type = models.CharField(max_length=60, help_text="Announced when the upload began.")
    size_bytes = models.PositiveBigIntegerField(help_text="Announced when the upload began.")

    # Results.
    sha256 = models.CharField(max_length=64, blank=True, help_text="Of the original file.")
    phash = models.BigIntegerField(
        null=True, blank=True, help_text="64-bit perceptual hash (signed); for clips, of a frame."
    )
    blur_score = models.FloatField(null=True, blank=True)
    brightness = models.FloatField(null=True, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True, help_text="Upright, in pixels.")
    height = models.PositiveIntegerField(null=True, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    captured_at = models.DateTimeField(
        null=True, blank=True, help_text="From the camera (EXIF / video metadata); can be wrong."
    )
    capture_gps = EncryptedTextField(
        null=True,
        blank=True,
        plaintext_max_length=40,
        help_text="'lat,lon' from the camera. Encrypted. Never in public copies.",
    )

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    uploaded_at = models.DateTimeField(null=True, blank=True)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    objects = ListingMediaQuerySet.as_manager()

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "created_at": INTERNAL,
        "updated_at": INTERNAL,
        "public_id": PUBLIC,
        "listing": INTERNAL,
        "kind": PUBLIC,
        "room": PUBLIC,
        "room_number": PUBLIC,
        "position": PUBLIC,
        "status": INTERNAL,
        "failure_code": INTERNAL,
        "attempts": INTERNAL,
        "content_type": INTERNAL,
        "size_bytes": INTERNAL,
        "sha256": INTERNAL,
        "phash": INTERNAL,
        "blur_score": INTERNAL,
        "brightness": INTERNAL,
        "width": PUBLIC,
        "height": PUBLIC,
        "duration_seconds": PUBLIC,
        "captured_at": PUBLIC,
        "capture_gps": SENSITIVE,
        "uploaded_by": PERSONAL,
        "uploaded_at": INTERNAL,
        "processing_started_at": INTERNAL,
        "processed_at": INTERNAL,
    }

    class Meta:
        verbose_name = "listing media"
        verbose_name_plural = "listing media"
        # Originals keep all metadata; board photos show the owner's number (ADR-0004).
        permissions = (("view_private_media", "Can open originals and To-Let board photos"),)
        indexes = (
            models.Index(fields=["listing", "kind", "status"], name="media_listing_kind_idx"),
            models.Index(fields=["status", "created_at"], name="media_status_idx"),
            models.Index(fields=["sha256"], name="media_sha256_idx"),
        )
        constraints = (
            models.CheckConstraint(
                condition=Q(kind__in=TEAM_KINDS, room="") | (~Q(kind__in=TEAM_KINDS) & ~Q(room="")),
                name="media_room_only_for_photos_and_clips",
            ),
            models.CheckConstraint(
                condition=Q(room_number__isnull=True) | Q(room_number__gte=1, room_number__lte=9),
                name="media_room_number_1_to_9",
            ),
            models.CheckConstraint(condition=Q(size_bytes__gt=0), name="media_size_positive"),
            # Every ready item has its fingerprint and processing time; pictures (photos, clips,
            # the board) also their pHash and size. A voice note has no picture.
            models.CheckConstraint(
                condition=~Q(status=MediaStatus.READY)
                | (
                    ~Q(sha256="")
                    & Q(processed_at__isnull=False)
                    & (Q(kind__in=VOICE_KINDS) | Q(phash__isnull=False, width__isnull=False))
                ),
                name="media_ready_has_results",
            ),
            models.CheckConstraint(
                condition=~Q(status=MediaStatus.READY, kind__in=RECORDED_KINDS)
                | Q(duration_seconds__isnull=False),
                name="media_ready_clip_or_voice_has_duration",
            ),
            models.CheckConstraint(
                condition=~Q(status=MediaStatus.FAILED) | ~Q(failure_code=""),
                name="media_failed_has_code",
            ),
        )

    def __str__(self) -> str:
        where = f" · {self.get_room_display()}" if self.room else ""
        return f"{self.get_kind_display()}{where} · {self.get_status_display()}"

    # --- Storage keys -----------------------------------------------------------------------

    @property
    def is_public_kind(self) -> bool:
        return self.kind in PUBLIC_KINDS

    @property
    def original_key(self) -> str:
        return f"private/originals/{self.public_id}"

    def variant_key(self, name: str) -> str:
        prefix = "public/media" if self.is_public_kind else "private/derived"
        return f"{prefix}/{self.public_id}/{name}"

    @property
    def variant_names(self) -> tuple[str, ...]:
        if self.kind in VOICE_KINDS:
            return ("voice.m4a",)  # the copy our team listens to (apps/media/audio.py)
        names = ("thumb.webp", "display.webp")
        return (*names, "clip.mp4") if self.kind == MediaKind.CLIP else names

    def storage_keys(self) -> list[str]:
        """Every object this item may have in storage (for deletion)."""
        return [self.original_key, *(self.variant_key(name) for name in self.variant_names)]

    # --- Derived values -----------------------------------------------------------------------

    @property
    def max_bytes(self) -> int:
        return max_bytes_for(self.kind)

    @property
    def capture_point(self) -> tuple[float, float] | None:
        """(latitude, longitude) from the camera, or None."""
        if not self.capture_gps:
            return None
        latitude, longitude = (float(part) for part in self.capture_gps.split(","))
        return latitude, longitude

    @property
    def quality_flags(self) -> list[str]:
        short_side = min(self.width, self.height) if self.width and self.height else None
        return rules.quality_flags(
            blur_score=self.blur_score, brightness=self.brightness, short_side=short_side
        )
