"""Request checks and response shapes for the media API (docs/data-model-v1.md §6)."""

from __future__ import annotations

from rest_framework import serializers

from apps.media import pipeline
from apps.media.models import TEAM_KINDS, ListingMedia, MediaKind, Room


class StartUploadSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=MediaKind.choices)
    room = serializers.ChoiceField(choices=Room.choices, required=False, allow_blank=True)
    room_number = serializers.IntegerField(
        min_value=1, max_value=9, required=False, allow_null=True
    )
    content_type = serializers.CharField(max_length=60)
    size_bytes = serializers.IntegerField(min_value=1)


def media_json(media: ListingMedia) -> dict:
    """One item for the owner's or our team's screens (never a public listing page: those show
    only PUBLIC fields of public kinds, P4-I01).

    The board photo (it shows the owner's number) and the voice notes carry no links here:
    they open only through the logged, role-checked openers (the ops console and the review
    screen: ops.console.open_private_media; the teammate's own sent-back note: the team API)."""
    return {
        "id": media.public_id,
        "kind": media.kind,
        "room": media.room or None,
        "room_number": media.room_number,
        "position": media.position,
        "status": media.status,
        "failure": media.failure_code or None,
        "width": media.width,
        "height": media.height,
        "duration_seconds": media.duration_seconds,
        "captured_at": media.captured_at,
        "quality_flags": media.quality_flags,
        "urls": {} if media.kind in TEAM_KINDS else pipeline.view_urls(media),
    }
