"""Team API for the field app, under /api/v1/team/ (ADR-0007 §2.3, tasks P3-I13 and P3-I10).

POST team/signin                          the staff name + password -> a session (P3-I10)
POST team/signout                         end it
GET  team/me                              who is signed in (and sets the CSRF cookie)
GET  team/areas                           our areas and their shapes, for the pin step offline
GET  team/drafts                          my homes (F1-01)
GET  team/drafts/{client_ref}             one draft
PUT  team/drafts/{client_ref}             create it (pin + size + type) or change answers
POST team/drafts/{client_ref}/consents    the owner's spoken Yes / No to one permission
POST team/drafts/{client_ref}/availability  when the home is free, as told on the call
POST team/drafts/{client_ref}/fix-voice   the reviewer's spoken note of a sent-back home (P3-I17)
POST team/drafts/{client_ref}/media-links  the small pictures (and the voice note) of my own
                                          home, each link logged (P3-I18)
POST team/drafts/{client_ref}/submit      Send (lifecycle.submit)

Staff with the Field team role only (ADR-0006), logged in with the staff password (session
cookie, CSRF-checked). Errors: {"detail", "error"} plus "fields" or "missing"; screens show
copy-deck words for the codes, never "detail".
"""

from __future__ import annotations

import hashlib
import json
from uuid import UUID

from django.contrib.auth import authenticate, login, logout
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import exceptions
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.accounts.throttles import IpRateThrottle
from apps.capture import service
from apps.capture.serializers import (
    AvailabilitySerializer,
    ConsentSerializer,
    DraftSerializer,
    MediaLinksSerializer,
    SignInSerializer,
)
from apps.capture.service import CaptureError
from apps.listings.lifecycle import TransitionError
from apps.listings.models import Locality
from apps.media import rules

# What each kind of call needs (the Field team role holds all of them; apps/ops/roles.py).
READ = ("listings.view_listing",)
WRITE = (
    *READ,
    "listings.add_home",
    "listings.change_home",
    "listings.add_lister",
    "listings.change_lister",
    "listings.add_listing",
    "listings.change_listing",
)
CONSENT = (*READ, "privacy.add_consentrecord", "privacy.change_consentrecord")
# Everything the phone app does (the lifecycle checks the last two itself on availability/Send).
APP = (*WRITE, *CONSENT[1:], "listings.submit_listing", "listings.update_availability")
# Lifecycle refusals that mean "the answer is not right" rather than "not now".
_BAD_INPUT = frozenset({"bad_state", "bad_date", "future", "bad_source", "bad_reason"})


class TeamWriteThrottle(SimpleRateThrottle):
    """Changes per staff member (rate: REST_FRAMEWORK DEFAULT_THROTTLE_RATES "team_write")."""

    scope = "team_write"

    def get_rate(self) -> str:
        try:
            return api_settings.DEFAULT_THROTTLE_RATES[self.scope]
        except KeyError as exc:
            raise ImproperlyConfigured(f"No throttle rate set for {self.scope!r}.") from exc

    def get_cache_key(self, request, view) -> str:
        return self.cache_format % {"scope": self.scope, "ident": request.user.pk}


def _codes(detail, prefix: str = "") -> dict[str, str]:
    """DRF's nested errors -> {"listing.rent_amount": "min_value"} (the first code per field)."""
    if isinstance(detail, dict):
        found: dict[str, str] = {}
        for key, value in detail.items():
            name = str(key) if key != api_settings.NON_FIELD_ERRORS_KEY else "answers"
            found.update(_codes(value, f"{prefix}.{name}" if prefix else name))
        return found
    first = detail[0] if isinstance(detail, list) and detail else detail
    return {prefix: getattr(first, "code", "invalid")}


class CodedErrors:
    """Every refusal carries an `error` code for the screens (copy deck error.<code>).
    Shared with the review API (apps/review/api.py, P3-I11), like TeamView below."""

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        if isinstance(response.data, dict) and "error" not in response.data:
            response.data["error"] = getattr(exc, "default_code", "error")
        return response


class TeamView(CodedErrors, APIView):
    authentication_classes = (SessionAuthentication,)
    read_needs: tuple[str, ...] = READ  # what GET needs
    write_needs: tuple[str, ...] = READ  # what PUT / POST need

    def get_throttles(self):
        return [TeamWriteThrottle()] if self.request.method in ("PUT", "POST") else []

    def initial(self, request: Request, *args, **kwargs) -> None:
        super().initial(request, *args, **kwargs)  # login, CSRF, throttles
        needs = self.read_needs if request.method == "GET" else self.write_needs
        if not (request.user.is_staff and request.user.has_perms(needs)):
            raise CaptureError("Your team role doesn't allow this.", code="no_role", status=403)

    def handle_exception(self, exc):
        if isinstance(exc, CaptureError):
            body = {"detail": exc.message, "error": exc.code}
            if exc.fields:
                body["fields"] = exc.fields
            return Response(body, status=exc.status)
        if isinstance(exc, TransitionError):
            status = 403 if exc.code in ("no_role", "not_allowed") else 409
            status = 400 if exc.code in _BAD_INPUT else status
            body = {"detail": str(exc), "error": exc.code}
            if exc.missing:
                body["missing"] = exc.missing
            return Response(body, status=status)
        if isinstance(exc, exceptions.ValidationError):
            fields = _codes(exc.detail)
            body = {"detail": "Some answers are not right.", "error": "invalid", "fields": fields}
            return Response(body, status=400)
        return super().handle_exception(exc)  # DRF's own refusals, with their code added


#  --- Signing in (P3-I10) -----------------------------------------------------------------------

# Wrong passwords for one staff name, per hour, before that name must wait (guessing guard on
# top of the per-IP limit; the admin login gets staff 2FA in P4-L01).
SIGNIN_FAILURES_PER_NAME = 10
SIGNIN_FAILURE_WINDOW_SECONDS = 3600


class TeamSignInThrottle(IpRateThrottle):
    scope = "team_signin"


def _failure_key(username: str) -> str:
    # A hash, so the cache never holds staff names in clear.
    return "team-signin-fail:" + hashlib.sha256(username.strip().lower().encode()).hexdigest()


def is_field_team(user) -> bool:
    return bool(user and user.is_active and user.is_staff and user.has_perms(APP))


class TeamSignInView(CodedErrors, APIView):
    """The staff name and password (ADR-0003: staff never use the phone-OTP login). Answers
    `wrong_password`, `no_role` (a staff member without the Field team role) or `throttled`.
    The review screen (P3-I11) signs in the same way, with its own role (`allowed`); the
    wrong-password count per name is shared, so the two pages give no extra guesses."""

    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (TeamSignInThrottle,)
    allowed = staticmethod(is_field_team)

    def post(self, request: Request) -> Response:
        # Login CSRF: another website must not sign this phone into an account it chose.
        SessionAuthentication().enforce_csrf(request)
        serializer = SignInSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        name, password = (
            serializer.validated_data["username"],
            serializer.validated_data["password"],
        )
        key = _failure_key(name)
        if cache.get(key, 0) >= SIGNIN_FAILURES_PER_NAME:
            raise exceptions.Throttled(wait=SIGNIN_FAILURE_WINDOW_SECONDS)
        user = authenticate(request._request, username=name, password=password)
        if user is None:
            cache.add(key, 0, SIGNIN_FAILURE_WINDOW_SECONDS)
            cache.incr(key)
            body = {"detail": "Wrong name or password.", "error": "wrong_password"}
            return Response(body, status=400)
        cache.delete(key)
        if not self.allowed(user):
            body = {"detail": "Your team role doesn't allow this.", "error": "no_role"}
            return Response(body, status=403)
        login(request._request, user)  # a new session id and a new CSRF token
        return Response(me_json(user))


class TeamSignOutView(CodedErrors, APIView):
    authentication_classes = (SessionAuthentication,)
    permission_classes = (AllowAny,)

    def post(self, request: Request) -> Response:
        logout(request._request)
        return Response({"detail": "Signed out."})


def me_json(user) -> dict:
    """`user` lets one phone keep each teammate's drafts apart."""
    return {
        "user": user.get_username(),
        "name": user.first_name or user.get_username(),
        "language": user.preferred_language or "",
    }


@method_decorator(ensure_csrf_cookie, name="dispatch")
class TeamMeView(TeamView):
    """Who is signed in. The app asks first thing, so this also sets the CSRF cookie."""

    read_needs = APP

    def get(self, request: Request) -> Response:
        return Response(me_json(request.user))


class AreasView(TeamView):
    """The areas we cover with their shapes (OpenStreetMap, ODbL), so the phone can name the
    area of a pin without internet. The server decides again when the draft arrives."""

    def get(self, request: Request) -> Response:
        areas = Locality.objects.filter(is_active=True, boundary__isnull=False).select_related(
            "parent"
        )
        return Response(
            {
                "attribution": "© OpenStreetMap contributors",
                "areas": [
                    {
                        "slug": area.slug,
                        "name": area.name,
                        "parent": area.parent.slug if area.parent else None,
                        "boundary": json.loads(area.boundary.geojson),
                    }
                    for area in areas.order_by("pk")
                ],
            }
        )


# --- Drafts (P3-I13) -------------------------------------------------------------------------


class DraftListView(TeamView):
    def get(self, request: Request) -> Response:
        drafts = service.my_drafts(request.user)
        return Response({"drafts": [service.draft_json(listing) for listing in drafts]})


class DraftView(TeamView):
    write_needs = WRITE

    def get(self, request: Request, client_ref: UUID) -> Response:
        return Response(service.draft_json(service.find(client_ref, by=request.user)))

    def put(self, request: Request, client_ref: UUID) -> Response:
        serializer = DraftSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        answers = serializer.validated_data
        listing, created = service.save_draft(client_ref, answers, by=request.user)
        return Response(service.draft_json(listing), status=201 if created else 200)


class ConsentView(TeamView):
    write_needs = CONSENT

    def post(self, request: Request, client_ref: UUID) -> Response:
        listing = service.find(client_ref, by=request.user)
        serializer = ConsentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        answer = serializer.validated_data
        service.record_consent(
            listing,
            purpose=answer["purpose"],
            granted=answer["granted"],
            by=request.user,
            when=answer.get("occurred_at"),
        )
        return Response(service.draft_json(listing))


class AvailabilityView(TeamView):
    # READ is enough here: the lifecycle checks update_availability itself.

    def post(self, request: Request, client_ref: UUID) -> Response:
        listing = service.find(client_ref, by=request.user)
        serializer = AvailabilitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        answer = serializer.validated_data
        listing = service.confirm_from_call(
            listing,
            by=request.user,
            state=answer["state"],
            available_from=answer.get("available_from"),
            occupied_until=answer.get("occupied_until"),
            occurred_at=answer["occurred_at"],
        )
        return Response(service.draft_json(listing))


class FixVoiceView(TeamView):
    """The reviewer's spoken note for the teammate's own sent-back home (P3-I17): a
    short-lived link, each listen logged. POST, so a link is never kept by a cache."""

    def post(self, request: Request, client_ref: UUID) -> Response:
        listing = service.find(client_ref, by=request.user)
        return Response({"url": service.fix_voice_url(listing, by=request.user)})


class MediaLinksView(TeamView):
    """The small pictures (and the voice note) of the teammate's own home, for the screens of a
    home reopened from our side (P3-I18): `{"links": {id: url}, "expires_in"}`, each link
    logged. POST, so a link is never kept by a cache."""

    def post(self, request: Request, client_ref: UUID) -> Response:
        listing = service.find(client_ref, by=request.user)
        serializer = MediaLinksSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        links = service.media_links(listing, serializer.validated_data["media"], by=request.user)
        return Response({"links": links, "expires_in": int(rules.VIEW_URL_TTL.total_seconds())})


class SubmitView(TeamView):
    # READ is enough here: the lifecycle checks submit_listing itself.

    def post(self, request: Request, client_ref: UUID) -> Response:
        listing = service.send(service.find(client_ref, by=request.user), by=request.user)
        return Response(service.draft_json(listing))
