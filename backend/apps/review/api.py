"""Review API for the simple review screen, under /api/v1/review/ (task P3-I11, F5 designs).

POST review/signin                        the staff name + password -> a session (Reviewer role)
POST review/signout                       end it
GET  review/me                            who is signed in (and sets the CSRF cookie)
GET  review/queue                         homes waiting, the longest-waiting first (F5-01)
GET  review/homes/{id}                    one home (F5-02, F5-03)
POST review/homes/{id}/open               the same, and its review starts (start_review)
POST review/homes/{id}/approve            Show to seekers (lifecycle.approve)
POST review/homes/{id}/send-back          {reason, note}: lifecycle.request_correction (F5-04)
POST review/homes/{id}/reject             {reason, note}: lifecycle.reject (F5-05)
POST review/homes/{id}/still-free         the owner said so on our call (after F5-08)
POST review/homes/{id}/rented             the owner said it is rented: lifecycle.mark_rented
POST review/homes/{id}/remove             {reason, note}: lifecycle.remove (F5-07)
POST review/homes/{id}/check              {level, result, document_type}: verification.record
POST review/homes/{id}/owner-phone        the owner's number: an audited "Show"
POST review/homes/{id}/media/{m}/{what}   a logged link to the board photo or a voice note

Staff with the Reviewer role (or Ops admin) only, signed in with the staff password (session
cookie, CSRF-checked), like the team API it shares its base with (apps/capture/api.py). The
lifecycle and the verification module check each action's own permission again. Errors:
{"detail", "error"} (+ "missing" or "fields"); screens show copy-deck words for the codes.
"""

from __future__ import annotations

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response

from apps.capture.api import TeamSignInView, TeamView, me_json
from apps.ops.models import CHECK_LEVELS
from apps.ops.verification import VerificationError
from apps.review import service
from apps.review.service import ReviewError

# What every call needs; each action's own permission is checked by the lifecycle.
REVIEW = ("listings.view_listing", "listings.review_listing")


def is_reviewer(user) -> bool:
    return bool(user and user.is_active and user.is_staff and user.has_perms(REVIEW))


class ReviewSignInView(TeamSignInView):
    """The team sign-in, for reviewers: a staff member without the Reviewer role gets
    `no_role` (and no session)."""

    allowed = staticmethod(is_reviewer)


class ReviewView(TeamView):
    read_needs = REVIEW
    write_needs = REVIEW

    def handle_exception(self, exc):
        if isinstance(exc, ReviewError):
            return Response({"detail": str(exc), "error": exc.code}, status=exc.status)
        if isinstance(exc, VerificationError):
            status = {"no_role": 403, "invalid": 400}.get(exc.code, 409)
            return Response({"detail": str(exc), "error": exc.code}, status=status)
        return super().handle_exception(exc)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        # Phone numbers, notes and short-lived links: never kept by a browser or a proxy.
        response["Cache-Control"] = "no-store"
        return response


@method_decorator(ensure_csrf_cookie, name="dispatch")
class MeView(ReviewView):
    """Who is signed in. The screen asks first thing, so this also sets the CSRF cookie."""

    def get(self, request: Request) -> Response:
        return Response(me_json(request.user))


class QueueView(ReviewView):
    def get(self, request: Request) -> Response:
        return Response(service.queue_json())


class HomeView(ReviewView):
    def get(self, request: Request, listing_id: str) -> Response:
        listing = service.find(listing_id)
        return Response(service.home_json(listing, request.user))


class OpenView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        listing = service.open_home(service.find(listing_id), by=request.user)
        return Response(service.home_json(listing, request.user))


def _after(listing, user) -> Response:
    """After a decision: the home's new state, and what is left to do."""
    queue = service.queue_json()
    return Response(
        {
            "id": listing.public_id,
            "state": listing.publication_state,
            "left": queue["count"],
            "next": queue["homes"][0]["id"] if queue["homes"] else None,
        }
    )


class ApproveView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        listing = service.approve(service.find(listing_id), by=request.user)
        return _after(listing, request.user)


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=30)
    # The screen's note box takes 500 characters, like the audit row that keeps it.
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class SendBackSerializer(ReasonSerializer):
    # The id of the reviewer's spoken note, sent first through the media API (P3-I17).
    voice = serializers.CharField(max_length=12, required=False, allow_blank=True, default="")


class SendBackView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        answer = _valid(SendBackSerializer, request)
        listing = service.send_back(service.find(listing_id), by=request.user, **answer)
        return _after(listing, request.user)


class RejectView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        answer = _valid(ReasonSerializer, request)
        listing = service.reject(service.find(listing_id), by=request.user, **answer)
        return _after(listing, request.user)


class RemoveView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        answer = _valid(ReasonSerializer, request)
        listing = service.remove(service.find(listing_id), by=request.user, **answer)
        return _after(listing, request.user)


class RentedView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        listing = service.mark_rented(service.find(listing_id), by=request.user)
        return _after(listing, request.user)


class StillFreeView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        listing = service.still_free(service.find(listing_id), by=request.user)
        return Response(service.home_json(listing, request.user))


class CheckSerializer(serializers.Serializer):
    level = serializers.ChoiceField(choices=[value for value, _ in CHECK_LEVELS])
    result = serializers.ChoiceField(choices=service.CHECK_RESULTS)
    document_type = serializers.ChoiceField(
        choices=service.DOCUMENT_TYPES, required=False, allow_blank=True, default=""
    )


class CheckView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        answer = _valid(CheckSerializer, request)
        listing = service.find(listing_id)
        service.record_check(listing, by=request.user, **answer)
        listing.refresh_from_db()
        return Response(service.home_json(listing, request.user))


class OwnerPhoneView(ReviewView):
    def post(self, request: Request, listing_id: str) -> Response:
        phone = service.owner_phone(service.find(listing_id), by=request.user)
        return Response({"phone": phone})


class MediaView(ReviewView):
    def post(self, request: Request, listing_id: str, media_id: str, what: str) -> Response:
        url = service.open_media(service.find(listing_id), media_id, what, by=request.user)
        return Response({"url": url})


def _valid(serializer_class, request: Request) -> dict:
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)
