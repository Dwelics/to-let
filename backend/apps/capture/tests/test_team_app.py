"""The team's phone app at /team/ and its sign-in (ADR-0007, task P3-I10). The screens
themselves are tested end to end in a real browser by scripts/e2e_team_app.py."""

from __future__ import annotations

import hashlib
import json
import re

import pytest
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts import staff_signin
from apps.capture import views
from apps.listings.tests.factories import make_locality
from apps.media import rules
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.ops.tests.factories import make_staff

pytestmark = pytest.mark.django_db

PASSWORD = "x" * 12  # apps/ops/tests/factories.make_staff


@pytest.fixture(autouse=True)
def _fresh_counters():
    cache.clear()  # rate limits and wrong-password counts live in the cache
    yield
    cache.clear()


@pytest.fixture
def team():
    return make_staff(FIELD_TEAM, first_name="Priya")


def browser() -> APIClient:
    """A client that checks CSRF like a real browser does."""
    return APIClient(enforce_csrf_checks=True)


def csrf(client: APIClient) -> str:
    client.get("/team/")
    return client.cookies["csrftoken"].value


def sign_in(client: APIClient, username: str, password: str = PASSWORD):
    token = csrf(client)
    return client.post(
        "/api/v1/team/signin",
        {"username": username, "password": password},
        format="json",
        HTTP_X_CSRFTOKEN=token,
    )


class TestThePage:
    def test_the_shell_loads_our_own_files_under_a_strict_policy(self, client, settings):
        settings.S3_PUBLIC_ENDPOINT_URL = "https://media.example.in/bucket"

        response = client.get("/team/")

        assert response.status_code == 200
        policy = response["Content-Security-Policy"]
        assert "script-src 'self';" in policy
        assert "style-src 'self';" in policy
        assert "connect-src 'self' https://media.example.in;" in policy  # photo uploads only
        assert "frame-ancestors 'none'" in policy
        assert "unsafe-inline" not in policy
        assert "unsafe-eval" not in policy
        html = response.content.decode()
        assert '<script type="module" src="/static/team/app.js"></script>' in html
        # Nothing inline that the policy would block (scripts, styles, handlers).
        assert not re.search(r"<script(?![^>]*\bsrc=)", html)
        assert not re.search(r"\sstyle=|\son[a-z]+=", html)
        assert "csrftoken" in response.cookies

    def test_the_page_holds_no_data(self, client, team):
        client.force_login(team)

        html = client.get("/team/").content.decode()

        assert team.username not in html
        assert "Priya" not in html

    def test_the_help_number_reaches_the_page(self, client, settings):
        settings.TEAM_HELP_PHONE = "+919876543210"

        response = client.get("/team/")

        assert 'data-help-phone="+919876543210"' in response.content.decode()

    def test_only_get(self, client):
        assert client.post("/team/").status_code == 405


class TestServiceWorker:
    def test_the_worker_keeps_every_app_file_and_is_never_cached(self, client):
        response = client.get("/team/sw.js")

        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/javascript")
        assert response["Cache-Control"] == "no-cache"
        source = response.content.decode()
        precache = json.loads(re.search(r"const PRECACHE = (\[.*?\]);", source).group(1))
        files = sorted(
            p.name for p in views.STATIC_DIR.iterdir() if p.suffix in views.STATIC_SUFFIXES
        )
        assert precache == ["/team/", *[f"/static/team/{name}" for name in files]]
        assert "app.js" in files
        assert "sw.js" not in files
        version = re.search(r'const VERSION = "([0-9a-f]{16})";', source).group(1)
        assert f'data-version="{version}"' in client.get("/team/").content.decode()

    def test_a_changed_file_gives_a_new_version(self, tmp_path, monkeypatch):
        for path in views.STATIC_DIR.iterdir():
            (tmp_path / path.name).write_bytes(path.read_bytes())
        monkeypatch.setattr(views, "STATIC_DIR", tmp_path)
        before = views._fingerprint()

        (tmp_path / "app.js").write_text("// changed", encoding="utf-8")

        assert views._fingerprint() != before

    def test_a_new_help_number_gives_a_new_version(self, settings):
        before = views._fingerprint()

        settings.TEAM_HELP_PHONE = "+919876543210"

        assert views._fingerprint() != before

    def test_production_works_the_version_out_once(self, settings, monkeypatch):
        settings.DEBUG = False
        views._cached_fingerprint.cache_clear()
        calls = []
        monkeypatch.setattr(views, "_fingerprint", lambda: calls.append(1) or "abc")

        assert views.app_version() == views.app_version() == "abc"
        assert len(calls) == 1
        views._cached_fingerprint.cache_clear()

    def test_the_manifest_opens_the_app_full_screen(self, client):
        response = client.get("/team/manifest.webmanifest")

        assert response["Content-Type"] == "application/manifest+json"
        manifest = response.json()
        assert (manifest["start_url"], manifest["scope"], manifest["display"]) == (
            "/team/",
            "/team/",
            "standalone",
        )
        for icon in manifest["icons"]:
            assert (views.STATIC_DIR / icon["src"].rsplit("/", 1)[1]).exists()


class TestVoiceNotes:
    """P3-I14: "Hold to speak" on F1-19 (static/team/voice.js). The recording itself is tested
    in a real browser with a fake microphone by scripts/e2e_team_app.py."""

    def test_the_phone_records_within_the_servers_limits(self):
        source = (views.STATIC_DIR / "voice.js").read_text(encoding="utf-8")

        longest = int(re.search(r"export const MAX_SECONDS = (\d+);", source).group(1))
        shortest = float(re.search(r"export const MIN_SECONDS = ([\d.]+);", source).group(1))
        formats = json.loads(re.search(r"const FORMATS = (\[.*?\]);", source).group(1))
        assert longest == rules.MAX_VOICE_SECONDS
        assert shortest > rules.MIN_VOICE_SECONDS  # a margin: the phone counts from its own start
        assert {name.split(";")[0] for name in formats} == rules.VOICE_CONTENT_TYPES

    def test_the_page_plays_its_own_recordings_and_the_reviewers_note(self, client, settings):
        settings.S3_PUBLIC_ENDPOINT_URL = "https://media.example.in/bucket"
        policy = client.get("/team/")["Content-Security-Policy"]

        # The phone plays the note it just recorded, and the reviewer's note from our storage.
        assert "media-src 'self' blob: https://media.example.in;" in policy


class TestStreetMap:
    """P3-I15: the street map on F1-03 (static/team/map.js). Dragging it is tested in a real
    browser by scripts/e2e_team_app.py."""

    OSM = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    # scripts/fetch_leaflet.py: Leaflet 1.9.4's dist/leaflet.js, checked against npm + jsDelivr.
    LEAFLET_SHA256 = "db49d009c841f5ca34a888c96511ae936fd9f5533e90d8b2c4d57596f4e5641a"

    def test_the_map_tiles_and_our_storage_are_the_only_images_from_elsewhere(
        self, client, settings
    ):
        settings.TEAM_MAP_TILES = self.OSM
        settings.S3_PUBLIC_ENDPOINT_URL = "https://media.example.in/bucket"

        response = client.get("/team/")

        policy = response["Content-Security-Policy"]
        # Our storage: the small pictures of a home reopened from our side (P3-I18).
        assert (
            "img-src 'self' blob: data: https://media.example.in https://tile.openstreetmap.org;"
            in policy
        )
        assert f'data-tiles="{self.OSM}"' in response.content.decode()

    @pytest.mark.parametrize(
        "address", ["", "http://tiles.example.in/{z}/{x}/{y}.png", "tiles/{z}/{x}/{y}.png"]
    )
    def test_no_https_tile_address_means_no_street_map(self, client, settings, address):
        settings.TEAM_MAP_TILES = address
        settings.S3_PUBLIC_ENDPOINT_URL = "https://media.example.in/bucket"

        response = client.get("/team/")

        assert (
            "img-src 'self' blob: data: https://media.example.in;"
            in response["Content-Security-Policy"]
        )
        assert 'data-tiles=""' in response.content.decode()

    def test_a_new_tile_address_gives_a_new_version(self, settings):
        settings.TEAM_MAP_TILES = self.OSM
        before = views._fingerprint()

        settings.TEAM_MAP_TILES = "https://tiles.example.in/{z}/{x}/{y}.png"

        assert views._fingerprint() != before

    def test_leaflet_is_the_checked_release_unchanged(self):
        source = (views.STATIC_DIR / "leaflet.js").read_bytes()

        assert hashlib.sha256(source).hexdigest() == self.LEAFLET_SHA256
        assert b"Leaflet 1.9.4" in source[:200]
        assert (views.STATIC_DIR / "leaflet-LICENSE.txt").read_text().startswith("BSD 2-Clause")

    def test_the_worker_never_keeps_other_addresses(self, client):
        """OSM's tile policy forbids keeping tiles for offline use: the service worker answers
        only for our own address (tiles, uploads and the API go straight to the network)."""
        source = client.get("/team/sw.js").content.decode()

        assert "if (url.origin !== self.location.origin" in source
        assert "tile.openstreetmap.org" not in source


class TestSignIn:
    def test_the_field_team_signs_in_with_the_staff_password(self, team):
        client = browser()

        response = sign_in(client, team.username)

        assert response.status_code == 200, response.json()
        assert response.json() == {"user": team.username, "name": "Priya", "language": "en"}
        assert client.get("/api/v1/team/me").json()["user"] == team.username
        assert client.get("/api/v1/team/drafts").status_code == 200

    def test_a_wrong_password_signs_nobody_in(self, team):
        client = browser()

        response = sign_in(client, team.username, "wrong-password")

        assert (response.status_code, response.json()["error"]) == (400, "wrong_password")
        assert client.get("/api/v1/team/me").json()["error"] == "not_authenticated"

    @pytest.mark.parametrize("roles", [(REVIEWER,), ()], ids=["reviewer", "no role"])
    def test_staff_without_the_field_team_role_stay_out(self, roles):
        member = make_staff(*roles)
        client = browser()

        response = sign_in(client, member.username)

        assert (response.status_code, response.json()["error"]) == (403, "no_role")
        assert client.get("/api/v1/team/me").json()["error"] == "not_authenticated"

    def test_a_seeker_account_is_not_a_team_account(self, django_user_model):
        seeker = django_user_model.objects.create_user(username="seeker-1", password=PASSWORD)

        response = sign_in(browser(), seeker.username)

        assert response.json()["error"] == "no_role"

    def test_another_website_cannot_sign_this_phone_in(self, team):
        client = browser()

        response = client.post(
            "/api/v1/team/signin",
            {"username": team.username, "password": PASSWORD},
            format="json",
        )

        assert (response.status_code, response.json()["error"]) == (403, "permission_denied")

    def test_ten_wrong_passwords_lock_that_name_for_an_hour(self, team):
        client = browser()
        for _ in range(staff_signin.FAILURES_PER_NAME):
            assert sign_in(client, team.username, "guess").status_code == 400

        response = sign_in(client, team.username)  # even the right password must wait

        assert (response.status_code, response.json()["error"]) == (429, "signin_locked")
        assert response["Retry-After"] == "3600"
        assert client.get("/api/v1/team/me").json()["error"] == "not_authenticated"
        assert other_member_still_signs_in()

    def test_the_wrong_password_count_holds_no_name(self, team):
        sign_in(browser(), team.username, "guess")

        key = staff_signin._key(team.username)
        assert team.username not in key
        assert cache.get(key) == 1

    def test_a_right_password_clears_the_count(self, team):
        client = browser()
        sign_in(client, team.username, "guess")

        sign_in(client, team.username)

        assert cache.get(staff_signin._key(team.username)) is None

    def test_tries_per_address_are_limited(self, team, settings):
        settings.REST_FRAMEWORK = {
            **settings.REST_FRAMEWORK,
            "DEFAULT_THROTTLE_RATES": {
                **settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
                "staff_signin": "2/hour",
            },
        }
        client = browser()
        sign_in(client, team.username, "guess")
        sign_in(client, team.username, "guess")

        response = sign_in(client, team.username)

        assert (response.status_code, response.json()["error"]) == (429, "throttled")

    def test_sign_out_ends_the_session(self, team):
        client = browser()
        sign_in(client, team.username)

        response = client.post(
            "/api/v1/team/signout",
            {},
            format="json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )

        assert response.status_code == 200
        assert client.get("/api/v1/team/me").json()["error"] == "not_authenticated"


def other_member_still_signs_in() -> bool:
    other = make_staff(FIELD_TEAM)
    return sign_in(browser(), other.username).status_code == 200


class TestMe:
    def test_me_sets_the_csrf_cookie(self, team):
        client = APIClient()
        client.force_login(team)

        response = client.get("/api/v1/team/me")

        assert response.status_code == 200
        assert "csrftoken" in response.cookies

    def test_a_reviewer_is_not_let_into_the_app(self):
        client = APIClient()
        client.force_login(make_staff(REVIEWER))

        response = client.get("/api/v1/team/me")

        assert (response.status_code, response.json()["error"]) == (403, "no_role")


class TestAreas:
    def test_the_areas_come_with_their_shapes_and_the_osm_credit(self, team):
        layout = make_locality(
            name="HSR Layout",
            slug="hsr-layout",
            boundary=MultiPolygon(Polygon.from_bbox((77.62, 12.90, 77.66, 12.93)), srid=4326),
        )
        make_locality(
            name="HSR Layout Sector 2",
            slug="hsr-layout-sector-2",
            parent=layout,
            boundary=MultiPolygon(Polygon.from_bbox((77.64, 12.90, 77.65, 12.91)), srid=4326),
        )
        make_locality(name="No shape yet", slug="no-shape")
        client = APIClient()
        client.force_login(team)

        answer = client.get("/api/v1/team/areas").json()

        assert answer["attribution"] == "© OpenStreetMap contributors"
        assert [(a["slug"], a["parent"]) for a in answer["areas"]] == [
            ("hsr-layout", None),
            ("hsr-layout-sector-2", "hsr-layout"),
        ]
        assert answer["areas"][1]["boundary"]["type"] == "MultiPolygon"

    def test_only_the_team_gets_them(self):
        assert APIClient().get("/api/v1/team/areas").status_code == 403
