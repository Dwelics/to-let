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
- every staff sign-in page, the back office's (Django admin) included, shares one guess limit
  per name and one per address (P3-I19), and every password check goes through it;
- every answer carries the security headers; our pages carry a strict CSP; API answers are
  never cached;
- open routes never show personal data (checked against seeded test data).
"""

from __future__ import annotations

import uuid

import pytest
from django.contrib import admin
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.cache import cache
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from rest_framework.test import APIClient

from apps.accounts import staff_signin
from apps.accounts.models import User
from apps.core.models import AuditLog
from apps.listings.models import Listing, PublicationState
from apps.listings.tests.factories import (
    make_lister,
    make_listing,
    make_listing_in,
    make_locality,
)
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.ops.tests.factories import make_staff
from apps.privacy.models import ConsentRecord
from apps.seeker import phone_views

pytestmark = pytest.mark.django_db

# Who may call each route (every route outside the ops console, which has its own tests).
OPEN = "open"  # anyone; no personal data
SIGN_IN = "sign-in"  # anyone; a staff name + password that starts a session: rate-limited
CODE_LOGIN = "code-login"  # anyone; a phone code or an app token in the body: rate-limited
SIGN_OUT = "sign-out"  # anyone; ends the caller's own session
# Anyone; the website's phone code and what it opens (P4-I04, P4-I14): forms with the CSRF
# token, the API's per-address limits, the number only to a signed-in seeker, never cached.
SEEKER_CODE = "seeker-code"
ACCOUNT = "account"  # any logged-in person (phone login or staff)
MEDIA = "media"  # logged in; the listing's owner or our team (apps/media/pipeline.py)
TEAM = "team"  # the field team (staff with the capture permissions)
REVIEW = "review"  # reviewers
# Demo mode only (ADR-0010 D-55): 404 whenever demo mode is off; its one-tap sign-in is a POST
# with the CSRF token, to demo accounts that have no password (apps/demo/tests).
DEMO = "demo"
# Meta's WhatsApp webhook (P4-I06): no session and no CSRF token; every POST must carry Meta's
# signature (HMAC-SHA256 with the app secret), else 403; with no secret set, 404.
WEBHOOK = "webhook"
# Post a home (ADR-0011): only a signed-in person who is not staff (the phone code first); a
# post's own pages and files only to its poster (anyone else: 404). Forms and the file starts
# are POSTs with the CSRF token.
POSTER = "poster"

ROUTES: dict[str, str] = {
    # Watch at "/" (ADR-0010 D-53): only homes seekers may see; its one script is our own file.
    "seeker-watch": OPEN,
    # Saved homes (D-54): public ids in a signed cookie, nothing personal; Save is a POST
    # with the CSRF token.
    "seeker-saved": OPEN,
    "seeker-save": OPEN,
    # The pages trust needs (P4-I12): words only.
    "seeker-privacy": OPEN,
    "seeker-terms": OPEN,
    "seeker-safety": OPEN,
    "seeker-grievance": OPEN,
    "seeker-help": OPEN,
    # A seeker's own account: only their own masked number; Sign out and Delete are POSTs
    # with the CSRF token (apps/seeker/tests/test_info.py).
    "seeker-account": OPEN,
    "seeker-sign-out": OPEN,
    "seeker-delete": OPEN,
    # What happened (P4-I05): the signed-in seeker's own calls only; else back to /me/.
    "seeker-called": OPEN,
    "seeker-answer-call": OPEN,
    # Report a problem (P4-I08) and "call me" (P4-I15): POST forms with the CSRF token,
    # limited per address; nothing personal comes back (apps/inbox/tests).
    "seeker-report": OPEN,
    "owner-list": OPEN,
    "healthz": OPEN,
    "readyz": OPEN,
    "team-app": OPEN,
    "team-sw": OPEN,
    "team-manifest": OPEN,
    "review-app": OPEN,
    "seeker-home": OPEN,  # a home seekers may see (P4-I01); anything else: the same 404 page
    "seeker-find": OPEN,  # search (P4-I02): the questions, plain GET forms
    # The place box (D-68): Bengaluru's areas (public OpenStreetMap data) while typing, and the
    # area of a point the person's own phone gave (answered, never kept).
    "seeker-areas": OPEN,
    "seeker-area-here": OPEN,
    # Chats (D-68): the homes whose number this person got; nothing for anyone else.
    "seeker-chats": OPEN,
    # The eye (D-68): a reel seen on Watch counts once a day for this browser; a count, no person.
    "seeker-seen": OPEN,
    "seeker-find-more": OPEN,
    "seeker-results": OPEN,  # only homes seekers may see; no personal data
    "seeker-map": OPEN,  # circles at masked points, never a pin
    # Public places from OpenStreetMap (D-52): a shipped file, no homes, nothing personal.
    "seeker-around": OPEN,
    "seeker-around-area": OPEN,  # a part of the area; any other address: back to the whole
    "robots-txt": OPEN,  # never names the back office's address
    "demo-try": DEMO,
    "whatsapp-webhook": WEBHOOK,
    "demo-sign-in": DEMO,
    "demo-tour": DEMO,
    "demo-tour-reset": DEMO,
    # The owner's phone (ADR-0011): our WhatsApp messages to demo owners, answered through the
    # real webhook code; demo mode only.
    "demo-phone": DEMO,
    "demo-phone-answer": DEMO,
    "post-start": OPEN,  # who are you; a signed-in person also sees their own posts
    "post-phone": SEEKER_CODE,
    "post-code": SEEKER_CODE,
    "post-new": POSTER,
    "post-video": POSTER,
    "post-media": POSTER,
    "post-media-done": POSTER,
    "post-sample": POSTER,  # demo mode only, and then the poster's own
    "post-finish": POSTER,
    "post-edit": POSTER,  # the review's Change (D-68): the poster's own post, before Send
    "premium": OPEN,  # what Premium gives (D-68); names a home only to its own poster
    "post-status": POSTER,
    "seeker-contact": SEEKER_CODE,  # F2-06; F2-08 (the number) only to a signed-in seeker
    "seeker-contact-code": SEEKER_CODE,  # F2-07: the code; the only page with a script
    "seeker-tell-me": SEEKER_CODE,  # "Tell me when one comes": the wish
    "seeker-tell-me-phone": SEEKER_CODE,
    "seeker-tell-me-code": SEEKER_CODE,
    "seeker-my-searches": SEEKER_CODE,  # the signed-in seeker's own saved searches
    "seeker-stop-search": SEEKER_CODE,  # POST only: stops one of the caller's own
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
    "area": "no-such-area",
    "role": "field",
    "step": "find",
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


# The seeker website's form pages (plain function views) and the methods they answer.
SEEKER_FORM_METHODS = {
    "seeker-contact": ["get", "post"],
    "seeker-contact-code": ["get", "post"],
    "seeker-tell-me": ["get", "post"],
    "seeker-tell-me-phone": ["get", "post"],
    "seeker-tell-me-code": ["get", "post"],
    "seeker-my-searches": ["get"],
    "seeker-stop-search": ["post"],
    "demo-try": ["get"],
    "whatsapp-webhook": ["get", "post"],
    "seeker-save": ["post"],
    "seeker-sign-out": ["post"],
    "seeker-delete": ["get", "post"],
    "seeker-answer-call": ["post"],
    "seeker-report": ["get", "post"],
    "owner-list": ["get", "post"],
    "demo-sign-in": ["post"],
    "demo-tour": ["get"],
    "demo-tour-reset": ["post"],
    "demo-phone": ["get"],
    "demo-phone-answer": ["post"],
    "post-phone": ["get", "post"],
    "post-code": ["get", "post"],
    "post-new": ["get", "post"],
    "post-media": ["post"],
    "post-media-done": ["post"],
    "post-sample": ["post"],
    "post-finish": ["get", "post"],
    "post-edit": ["get", "post"],
    "seeker-seen": ["post"],
}


def methods_of(name: str) -> list[str]:
    """The HTTP methods the route's view answers (DRF views list their handlers)."""
    if name in SEEKER_FORM_METHODS:
        return SEEKER_FORM_METHODS[name]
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


@pytest.mark.parametrize(("name", "method"), calls(WEBHOOK))
def test_the_webhook_needs_metas_signature_and_does_not_exist_unset(name, method, settings):
    settings.WHATSAPP_APP_SECRET = ""
    settings.WHATSAPP_VERIFY_TOKEN = ""
    assert getattr(APIClient(), method)(url_of(name)).status_code == 404

    settings.WHATSAPP_APP_SECRET = "an-app-secret-for-tests"
    settings.WHATSAPP_VERIFY_TOKEN = "a-verify-token-for-tests"
    response = getattr(APIClient(), method)(url_of(name), {"hub.mode": "subscribe"})

    assert response.status_code == 403, (name, method, response.status_code)


@pytest.mark.parametrize(("name", "method"), calls(DEMO))
def test_demo_routes_do_not_exist_while_demo_mode_is_off(name, method, settings):
    settings.DEMO_MODE = False
    admin = User.objects.create_superuser(username="root-demo", password="x" * 12)

    for client in (APIClient(), signed_in(admin)):
        response = getattr(client, method)(url_of(name))

        assert response.status_code == 404, (name, method, response.status_code)


# --- Who may call what ---------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "method"), calls(POSTER))
def test_a_post_answers_only_its_poster(name, method):
    other = User.objects.create_user(username="u-not-the-poster", phone="9811122244")
    clients = [Client(), signed_in(make_staff(REVIEWER))]
    if name != "post-new":  # a new post is anyone's own (after the phone code)
        clients.append(signed_in(other))
    # No post yet: the phone code first (a staff session is not a poster); a post's own pages
    # and files: the same 404 for anyone but its poster.
    expected = 303 if name == "post-new" else 404

    for client in clients:
        response = getattr(client, method)(url_of(name), {})

        assert response.status_code == expected, (name, method, response.status_code)


@pytest.mark.parametrize(("name", "method"), [(n, m) for n, m in calls(POSTER) if m in UNSAFE])
def test_a_posters_forms_need_the_csrf_token(name, method):
    poster = User.objects.create_user(username="u-poster-csrf", phone="9811122255")
    client = Client(enforce_csrf_checks=True)
    client.force_login(poster)

    response = getattr(client, method)(url_of(name), {})

    assert response.status_code == 403, (name, method, response.status_code)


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


@pytest.mark.parametrize(("name", "method"), [(n, m) for n, m in calls(SEEKER_CODE) if m in UNSAFE])
def test_the_websites_phone_code_forms_need_the_csrf_token(name, method):
    response = getattr(Client(enforce_csrf_checks=True), method)(url_of(name), {})

    assert response.status_code == 403, (name, method, response.status_code)


def test_the_websites_phone_code_pages_share_the_apis_limits():
    # The same per-address counters as the API's code routes (apps/accounts/throttles.py).
    assert phone_views.OtpRequestThrottle is views_throttle("accounts:otp-request")
    assert phone_views.OtpVerifyThrottle is views_throttle("accounts:otp-verify")


def views_throttle(name: str):
    (throttle,) = view_class(name).throttle_classes
    return throttle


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


# --- One guess limit for every staff sign-in page (P3-I19) ---------------------------------------
# The same staff password works on the team app, the review screen and the back office (the
# Django admin at DJANGO_ADMIN_URL), so a limit on one page alone is got round on another.
STAFF_PAGES = ("team", "review", "admin")
STAFF_PASSWORD = "x" * 12  # make_staff


@pytest.fixture
def fresh_counters():
    cache.clear()  # the counts live in the cache
    yield
    cache.clear()


def try_sign_in(page: str, username: str, password: str) -> str:
    """One try on a page, as a browser makes it: "in", "wrong", "locked" or "too many"."""
    if page == "admin":
        client = Client()
        body = client.post(
            reverse("admin:login"),
            {"username": username, "password": password, "next": reverse("admin:index")},
        ).content.decode()
        if "_auth_user_id" in client.session:
            return "in"
        if staff_signin.LOCKED_WORDS in body:
            return "locked"
        return "too many" if staff_signin.ADDRESS_WORDS in body else "wrong"
    client = APIClient(enforce_csrf_checks=True)
    client.get(f"/{page}/")  # the CSRF cookie
    response = client.post(
        f"/api/v1/{page}/signin",
        {"username": username, "password": password},
        format="json",
        HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
    )
    if response.status_code == 200:
        return "in"
    error = response.json()["error"]
    return {"wrong_password": "wrong", "signin_locked": "locked", "throttled": "too many"}[error]


@pytest.mark.usefixtures("fresh_counters")
@pytest.mark.parametrize("locked_on", STAFF_PAGES)
def test_ten_wrong_passwords_on_any_staff_page_lock_the_name_on_every_page(locked_on):
    member = make_staff(FIELD_TEAM, REVIEWER)
    for _ in range(staff_signin.FAILURES_PER_NAME):
        assert try_sign_in(locked_on, member.username, "guess") == "wrong"

    answers = {page: try_sign_in(page, member.username, STAFF_PASSWORD) for page in STAFF_PAGES}

    assert answers == dict.fromkeys(STAFF_PAGES, "locked")  # even the right password waits
    assert try_sign_in(locked_on, make_staff(FIELD_TEAM, REVIEWER).username, STAFF_PASSWORD) == "in"


@pytest.mark.usefixtures("fresh_counters")
def test_one_limit_of_tries_per_address_for_every_staff_page(settings):
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {
            **settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
            "staff_signin": "3/hour",
        },
    }
    member = make_staff(FIELD_TEAM, REVIEWER)
    for page in STAFF_PAGES:  # one try on each page uses up the address's three
        assert try_sign_in(page, member.username, "guess") == "wrong"

    answers = {page: try_sign_in(page, member.username, STAFF_PASSWORD) for page in STAFF_PAGES}

    assert answers == dict.fromkeys(STAFF_PAGES, "too many")


def test_every_password_check_goes_through_the_guess_limit(settings):
    # The only backend: a page added later that calls authenticate() gets the name lock too.
    assert settings.AUTHENTICATION_BACKENDS == ["apps.accounts.staff_signin.GuardedModelBackend"]
    assert admin.site.login_form is staff_signin.AdminSignInForm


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


def test_seekers_pages_run_no_script_at_all():
    # Drawn on the server (ADR-0009): stricter than the staff pages, nothing may run.
    listing = make_listing_in(PublicationState.PUBLISHED)
    # Find a home's start runs one small file of our own for its place box (D-68): checked below.
    pages = [url_of(n) for n in ("seeker-home", "seeker-find-more",
                                 "seeker-results", "seeker-map", "seeker-around",
                                 "seeker-around-area")]  # fmt: skip
    for url in (*pages, reverse("seeker-home", args=[listing.public_id])):
        policy = APIClient().get(url)["Content-Security-Policy"]
        rules = {part.split()[0]: part.split()[1:] for part in policy.split(";") if part.strip()}

        assert rules["default-src"] == ["'none'"], url
        assert "script-src" not in rules, url
        assert rules["frame-ancestors"] == ["'none'"], url
        assert rules["base-uri"] == ["'none'"], url
        assert "'unsafe-inline'" not in policy, url


def test_only_the_code_page_and_watch_run_a_script_and_only_our_own_file():
    # ADR-0009 §2.10: WebOTP needs a few lines of script; ADR-0010 D-53: Watch plays the home in
    # view and saves without a reload. Nothing inline, nothing from others, nowhere else.
    make_listing_in(PublicationState.PUBLISHED)
    watch = Client().get(url_of("seeker-watch"))
    rules = {
        part.split()[0]: part.split()[1:]
        for part in watch["Content-Security-Policy"].split(";")
        if part.strip()
    }
    assert rules["default-src"] == ["'none'"]
    assert rules["script-src"] == ["'self'"]
    assert rules["connect-src"] == ["'self'"]
    assert "'unsafe-inline'" not in watch["Content-Security-Policy"]
    # The start's place box (D-68): our own file, and our own address only.
    start = Client().get(url_of("seeker-find"))["Content-Security-Policy"]
    rules = {part.split()[0]: part.split()[1:] for part in start.split(";") if part.strip()}
    assert rules["script-src"] == ["'self'"]
    assert rules["connect-src"] == ["'self'"]
    assert "'unsafe-inline'" not in start
    for name in routes(SEEKER_CODE):
        if "post" not in methods_of(name) or "get" not in methods_of(name):
            continue
        response = Client().get(url_of(name))
        if response.status_code in (301, 302, 303):  # a step that needs the one before it
            continue
        policy = response["Content-Security-Policy"]
        rules = {part.split()[0]: part.split()[1:] for part in policy.split(";") if part.strip()}
        assert rules["default-src"] == ["'none'"], name
        assert rules.get("script-src", []) in ([], ["'self'"]), name
        assert "'unsafe-inline'" not in policy, name
        # A made-up home's address answers the "not shown now" page, which has no form.
        assert rules["form-action"] in (["'self'"], ["'none'"]), name


@pytest.mark.parametrize("name", routes(SEEKER_CODE))
def test_the_phone_code_pages_are_never_cached(name):
    response = getattr(Client(), methods_of(name)[0])(url_of(name))

    if response.status_code == 200:
        assert "no-store" in response["Cache-Control"], name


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

    for name in routes(OPEN, SEEKER_CODE):
        body = getattr(APIClient(), methods_of(name)[0])(url_of(name)).content.decode()
        for value in private:
            assert value not in body, (name, value)


def test_a_shown_homes_page_shows_no_personal_data():
    lister = make_lister(display_name="Ramesh Kumar", phone="9876501234")
    listing = make_listing_in(PublicationState.PUBLISHED, lister=lister)
    home = listing.home
    home.address, home.building_name = "No. 42, 5th Cross", "Lakshmi Nilaya"
    home.save()
    pin = f"{home.location.y:.4f}"

    response = APIClient().get(reverse("seeker-home", args=[listing.public_id]))

    body = response.content.decode()
    assert response.status_code == 200
    for value in ("9876501234", "Ramesh Kumar", "No. 42", "Lakshmi Nilaya", pin):
        assert value not in body, value
