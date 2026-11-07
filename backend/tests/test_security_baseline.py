"""Security baseline for every endpoint (task P3-T01).

Each app tests its own rules in detail (login limits and login CSRF: accounts; owner-only
media: media; a teammate's own drafts: capture; the reviewer's logged views: review). This file
checks what must hold for ALL of them, and it fails as soon as a new endpoint appears that is
not in ROUTES below, so nobody can add one without saying who may call it:
- without a login, only the open routes answer; the rest refuse;
- a phone-login account (seeker or owner) can't use the team or review APIs; the field team
  can't use the review API; a reviewer can't change field drafts;
- a signed-in browser can't change anything without the CSRF token;
- open routes that take input are rate-limited;
- every answer carries the security headers; our pages carry a strict CSP; API answers are
  never cached;
- open routes never show personal data (checked against seeded test data).
"""

from __future__ import annotations

import uuid

import pytest
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.core.models import AuditLog
from apps.listings.models import Listing, PublicationState
from apps.listings.tests.factories import make_lister, make_listing, make_locality
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.ops.tests.factories import make_staff
from apps.privacy.models import ConsentRecord

pytestmark = pytest.mark.django_db

# Who may call each route (every route outside the ops console, which has its own tests).
OPEN = "open"  # anyone; no personal data
SIGN_IN = "sign-in"  # anyone; a staff name + password that starts a session: rate-limited
CODE_LOGIN = "code-login"  # anyone; a phone code or an app token in the body: rate-limited
SIGN_OUT = "sign-out"  # anyone; ends the caller's own session
ACCOUNT = "account"  # any logged-in person (phone login or staff)
MEDIA = "media"  # logged in; the listing's owner or our team (apps/media/pipeline.py)
TEAM = "team"  # the field team (staff with the capture permissions)
REVIEW = "review"  # reviewers

ROUTES: dict[str, str] = {
    "healthz": OPEN,
    "readyz": OPEN,
    "team-app": OPEN,
    "team-sw": OPEN,
    "team-manifest": OPEN,
    "review-app": OPEN,
    "accounts:otp-request": CODE_LOGIN,
    "accounts:otp-verify": CODE_LOGIN,
    "accounts:token-refresh": CODE_LOGIN,
    "team-signin": SIGN_IN,
    "review-signin": SIGN_IN,
    "team-signout": SIGN_OUT,
    "review-signout": SIGN_OUT,
    "accounts:logout": ACCOUNT,
    "accounts:me": ACCOUNT,
    "accounts:me-delete": ACCOUNT,
    "media:listing-media": MEDIA,
    "media:media-finish": MEDIA,
    "media:media-item": MEDIA,
    "team-me": TEAM,
    "team-areas": TEAM,
    "team-drafts": TEAM,
    "team-draft": TEAM,
    "team-draft-consents": TEAM,
    "team-draft-availability": TEAM,
    "team-draft-submit": TEAM,
    "team-draft-fix-voice": TEAM,
    "team-draft-media-links": TEAM,
    "review-me": REVIEW,
    "review-queue": REVIEW,
    "review-home": REVIEW,
    "review-open": REVIEW,
    "review-approve": REVIEW,
    "review-send-back": REVIEW,
    "review-reject": REVIEW,
    "review-still-free": REVIEW,
    "review-rented": REVIEW,
    "review-remove": REVIEW,
    "review-check": REVIEW,
    "review-owner-phone": REVIEW,
    "review-media": REVIEW,
}

# Values for the URL parts; nothing has to exist (refusals come before any lookup).
SAMPLE_KWARGS = {
    "client_ref": uuid.UUID("00000000-0000-4000-8000-000000000001"),
    "public_id": "abc123def456",
    "listing_id": "abc123def456",
    "media_id": "abc123def456",
    "what": "original",
}
UNSAFE = ("post", "put", "patch", "delete")


def _walk(patterns, namespace: str = ""):
    for entry in patterns:
        if isinstance(entry, URLResolver):
            if entry.namespace == "admin":
                continue
            inner = f"{namespace}{entry.namespace}:" if entry.namespace else namespace
            yield from _walk(entry.url_patterns, inner)
        elif isinstance(entry, URLPattern) and entry.name:
            yield f"{namespace}{entry.name}", entry


ALL = dict(_walk(get_resolver().url_patterns))


def url_of(name: str) -> str:
    pattern = ALL[name]
    kwargs = {key: SAMPLE_KWARGS[key] for key in pattern.pattern.converters}
    return reverse(name, kwargs=kwargs)


def methods_of(name: str) -> list[str]:
    """The HTTP methods the route's view answers (DRF views list their handlers)."""
    view = ALL[name].callback
    cls = getattr(view, "cls", None) or getattr(view, "view_class", None)
    if cls is None:  # a plain function view: our pages and the health checks are GET only
        return ["get"]
    return [m for m in ("get", *UNSAFE) if hasattr(cls, m)]


def view_class(name: str):
    view = ALL[name].callback
    return getattr(view, "cls", None) or getattr(view, "view_class", None)


def routes(*kinds: str) -> list[str]:
    return [name for name, kind in ROUTES.items() if kind in kinds]


def calls(*kinds: str) -> list[tuple[str, str]]:
    return [(name, method) for name in routes(*kinds) for method in methods_of(name)]


def call(client, name: str, method: str):
    return getattr(client, method)(url_of(name), {}, format="json")


def signed_in(user, **client_options) -> APIClient:
    client = APIClient(**client_options)
    client.force_login(user)
    return client


# --- The table itself --------------------------------------------------------------------------


def test_every_route_says_who_may_call_it():
    unlisted = sorted(ALL.keys() - ROUTES.keys())
    gone = sorted(ROUTES.keys() - ALL.keys())

    assert not unlisted, f"add these routes to ROUTES with who may call them: {unlisted}"
    assert not gone, f"these routes no longer exist: {gone}"


# --- Who may call what ---------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "method"), calls(ACCOUNT, MEDIA, TEAM, REVIEW))
def test_without_a_login_nothing_answers(name, method):
    response = call(APIClient(), name, method)

    assert response.status_code in (401, 403), (name, method, response.status_code)


@pytest.mark.parametrize(("name", "method"), calls(TEAM, REVIEW))
def test_a_phone_login_account_cannot_use_the_team_or_review_apis(name, method):
    seeker = User.objects.create_user(username="u-seeker", phone="9811122233")

    response = call(signed_in(seeker), name, method)

    assert response.status_code == 403, (name, method, response.status_code)


@pytest.mark.parametrize(("name", "method"), calls(REVIEW))
def test_the_field_team_cannot_use_the_review_api(name, method):
    response = call(signed_in(make_staff(FIELD_TEAM)), name, method)

    assert response.status_code == 403, (name, method, response.status_code)


@pytest.mark.parametrize(("name", "method"), [(n, m) for n, m in calls(TEAM) if m in UNSAFE])
def test_a_reviewer_cannot_change_field_drafts(name, method):
    response = call(signed_in(make_staff(REVIEWER)), name, method)

    # 403: no capture permission; 404: a reviewer has no drafts of their own to touch.
    assert response.status_code in (403, 404), (name, method, response.status_code)


def test_a_teammate_cannot_open_or_change_another_teammates_draft():
    box = Polygon.from_bbox((77.63, 12.90, 77.65, 12.92))
    make_locality(name="HSR Sector 2", slug="hsr-sector-2", boundary=MultiPolygon(box, srid=4326))
    basics = {
        "location": {"lat": 12.9116, "lng": 77.6387, "accuracy_m": 8},
        "home": {"bhk": "2bhk", "home_type": "house_portion"},
    }
    ref = uuid.uuid4()
    draft = f"/api/v1/team/drafts/{ref}"
    assert signed_in(make_staff(FIELD_TEAM)).put(draft, basics, format="json").status_code == 201
    other = signed_in(make_staff(FIELD_TEAM))

    answers = [
        other.get(draft),
        other.put(draft, {**basics, "home": {"bhk": "3bhk", "home_type": "house_portion"}}),
        other.post(f"{draft}/consents", {}, format="json"),
        other.post(f"{draft}/availability", {}, format="json"),
        other.post(f"{draft}/submit", {}, format="json"),
        other.post(f"{draft}/fix-voice", {}, format="json"),
        other.post(f"{draft}/media-links", {"media": ["abc123def456"]}, format="json"),
    ]

    assert [a.status_code for a in answers] == [404] * 7  # the same as "no such draft"
    listing = Listing.objects.select_related("home").get(client_ref=ref)
    assert (listing.home.bhk, listing.publication_state) == ("2bhk", PublicationState.DRAFT)
    assert not ConsentRecord.objects.exists()
    assert list(AuditLog.objects.values_list("action", flat=True)) == ["capture.create"]


# --- CSRF -----------------------------------------------------------------------------------------
# A cookie gives power only to session routes; the phone-code and token routes take what they
# need in the body (the app has no cookies). The web's code login is checked separately below.


@pytest.mark.parametrize(
    ("name", "method"),
    [(n, m) for n, m in calls(SIGN_IN, SIGN_OUT, ACCOUNT, MEDIA, TEAM, REVIEW) if m in UNSAFE],
)
def test_a_signed_in_browser_changes_nothing_without_the_csrf_token(name, method):
    # A superuser holds every permission, so only the missing token can refuse the call.
    admin = User.objects.create_superuser(username="root-1", password="x" * 12)
    client = signed_in(admin, enforce_csrf_checks=True)

    response = call(client, name, method)

    assert response.status_code == 403, (name, method, response.status_code)
    assert "CSRF" in response.json()["detail"], (name, method)
    assert User.objects.filter(pk=admin.pk, is_active=True).exists()


# --- Rate limits ---------------------------------------------------------------------------------


def test_the_websites_code_login_needs_the_csrf_token(settings):
    client = APIClient(enforce_csrf_checks=True)
    body = {
        "phone": "9811122255",
        "code": "123456",
        "privacy_notice_version": settings.PRIVACY_NOTICE_VERSION,
        "client": "web",
    }

    response = client.post(reverse("accounts:otp-verify"), body, format="json")

    assert response.status_code == 403
    assert "CSRF" in response.json()["detail"]


@pytest.mark.parametrize("name", routes(SIGN_IN, CODE_LOGIN))
def test_open_routes_that_take_input_are_rate_limited(name):
    assert view_class(name).throttle_classes, f"{name} has no rate limit"


# --- Headers -------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", list(ROUTES))
def test_every_answer_carries_the_security_headers(name):
    response = getattr(APIClient(), methods_of(name)[0])(url_of(name))

    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Frame-Options"] == "DENY"
    assert response["Referrer-Policy"] == "same-origin"
    assert response["Cross-Origin-Opener-Policy"] == "same-origin"


@pytest.mark.parametrize("name", ["team-app", "review-app"])
def test_our_pages_carry_a_strict_content_security_policy(name):
    policy = APIClient().get(url_of(name))["Content-Security-Policy"]
    rules = {part.split()[0]: part.split()[1:] for part in policy.split(";") if part.strip()}

    assert rules["default-src"] == ["'self'"]
    assert rules["script-src"] == ["'self'"]  # no inline or eval'd scripts
    assert rules["object-src"] == ["'none'"]
    assert rules["frame-ancestors"] == ["'none'"]
    assert rules["base-uri"] == ["'none'"]
    assert "'unsafe-inline'" not in policy
    assert "'unsafe-eval'" not in policy


@pytest.mark.parametrize("name", [n for n in ROUTES if url_of(n).startswith("/api/")])
def test_api_answers_are_never_cached(name):
    response = getattr(APIClient(), methods_of(name)[0])(url_of(name), {}, format="json")

    assert "no-store" in response["Cache-Control"], name


def test_a_signed_in_answer_with_a_phone_is_never_cached():
    person = User.objects.create_user(username="u-cache", phone="9811122244")

    response = signed_in(person).get(reverse("accounts:me"))

    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]


# --- No personal data on open routes --------------------------------------------------------------


def test_open_routes_show_no_personal_data():
    lister = make_lister(display_name="Ramesh Kumar", phone="9876501234")
    listing = make_listing(lister=lister)
    User.objects.create_user(username="u-private", phone="9876505678", first_name="Savitha")
    private = ["9876501234", "9876505678", "Ramesh Kumar", "Savitha", listing.home.address]
    private = [value for value in private if value]

    for name in routes(OPEN):
        body = APIClient().get(url_of(name)).content.decode()
        for value in private:
            assert value not in body, (name, value)
