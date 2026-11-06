"""Media API, under /api/v1/ (ADR-0004; contract: docs/data-model-v1.md §6). Staff or the
listing's owner only; our team's voice notes are staff only (P3-I14).

GET    listings/{id}/media   the listing's photos, clips, board photo (+ voice notes for staff),
                             with short-lived links
POST   listings/{id}/media   start an upload -> a presigned PUT URL (rate-limited)
POST   media/{id}/finish     the file is uploaded -> check it; photos are processed at once
DELETE media/{id}            remove an item and its files
"""

from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.listings.models import Listing
from apps.media import pipeline
from apps.media.errors import MediaError
from apps.media.models import ListingMedia
from apps.media.serializers import StartUploadSerializer, media_json


class MediaUploadThrottle(SimpleRateThrottle):
    """Upload starts per user (rate: settings REST_FRAMEWORK DEFAULT_THROTTLE_RATES)."""

    scope = "media_upload"

    def get_rate(self) -> str:
        try:
            return api_settings.DEFAULT_THROTTLE_RATES[self.scope]
        except KeyError as exc:
            raise ImproperlyConfigured(f"No throttle rate set for {self.scope!r}.") from exc

    def get_cache_key(self, request, view) -> str:
        return self.cache_format % {"scope": self.scope, "ident": request.user.pk}


class _MediaView(APIView):
    def handle_exception(self, exc):
        if isinstance(exc, MediaError):
            return Response({"detail": exc.message, "error": exc.code}, status=exc.status)
        return super().handle_exception(exc)


def _listing(public_id: str) -> Listing:
    listing = Listing.objects.select_related("lister").filter(public_id=public_id).first()
    if listing is None:
        raise MediaError("No such listing.", code="not_found", status=404)
    return listing


def _media(public_id: str) -> ListingMedia:
    media = (
        ListingMedia.objects.select_related("listing__lister", "listing__home")
        .filter(public_id=public_id)
        .first()
    )
    if media is None:
        raise MediaError("No such photo or clip.", code="not_found", status=404)
    return media


class ListingMediaView(_MediaView):
    def get_throttles(self):
        return [MediaUploadThrottle()] if self.request.method == "POST" else []

    def get(self, request: Request, public_id: str) -> Response:
        items = pipeline.media_for(_listing(public_id), request.user)
        return Response({"media": [media_json(item) for item in items]})

    def post(self, request: Request, public_id: str) -> Response:
        listing = _listing(public_id)
        pipeline.require_manager(listing, request.user)
        serializer = StartUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        media, ticket = pipeline.start_upload(
            listing,
            by=request.user,
            kind=data["kind"],
            content_type=data["content_type"],
            size_bytes=data["size_bytes"],
            room=data.get("room", ""),
            room_number=data.get("room_number"),
        )
        upload = {
            "method": ticket.method,
            "url": ticket.url,
            "headers": ticket.headers,
            "expires_in": ticket.expires_in,
        }
        return Response({"media": media_json(media), "upload": upload}, status=201)


class MediaFinishView(_MediaView):
    def post(self, request: Request, public_id: str) -> Response:
        media = pipeline.finish_upload(_media(public_id), by=request.user)
        return Response({"media": media_json(media)})


class MediaItemView(_MediaView):
    def delete(self, request: Request, public_id: str) -> Response:
        pipeline.remove(_media(public_id), by=request.user)
        return Response(status=204)
