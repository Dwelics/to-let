"""The team's phone app at /team/ (ADR-0007 §2.1, task P3-I10).

Three small responses; everything else is static JavaScript that talks to the team API:
- /team/                       the app shell: one empty page that loads static/team/app.js;
- /team/sw.js                  the service worker. Served from /team/ so it may control /team/
                               (a worker controls only pages under its own folder);
- /team/manifest.webmanifest   lets the team add the app to the phone's home screen.

None of them holds data: drafts live on the phone (IndexedDB) and on the server behind the
team API. The pages get a strict Content-Security-Policy: our own scripts only, uploads only to
our storage.
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.utils.csp import CSP
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static" / "team"
SHELL_TEMPLATE = APP_DIR / "templates" / "capture" / "team.html"
WORKER_SOURCE = APP_DIR / "team_sw.js"
# The files the phone keeps for offline use (everything in static/team).
STATIC_SUFFIXES = (".js", ".css", ".svg", ".png")


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def map_tiles() -> str:
    """The street-map tile address for F1-03 (P3-I15), or "" (no street map). Only https."""
    tiles = settings.TEAM_MAP_TILES.strip()
    return tiles if tiles.startswith("https://") and _origin(tiles) else ""


def team_csp() -> dict[str, list[str]]:
    """Our own files only. Photos go straight to our storage (ADR-0004), so that one other
    address may be called; photos taken on the phone show as local blobs, and those already
    sent as small pictures from our storage through short-lived, logged links (P3-I18). The
    street map's tiles (P3-I15) are the only images from elsewhere. The reviewer's spoken note
    (P3-I17) and the teammate's own voice note play from our storage the same way."""
    storage = _origin(settings.S3_PUBLIC_ENDPOINT_URL)
    ours = [storage] if storage else []
    connect = [CSP.SELF, *ours]
    tiles = _origin(map_tiles()) if map_tiles() else None
    return {
        "default-src": [CSP.SELF],
        "script-src": [CSP.SELF],
        "style-src": [CSP.SELF],
        "img-src": [CSP.SELF, "blob:", "data:", *ours, *([tiles] if tiles else [])],
        "media-src": [CSP.SELF, "blob:", *ours],
        "connect-src": connect,
        "worker-src": [CSP.SELF],
        "manifest-src": [CSP.SELF],
        "object-src": [CSP.NONE],
        "base-uri": [CSP.NONE],
        "form-action": [CSP.SELF],
        "frame-ancestors": [CSP.NONE],
    }


def _with_csp(response: HttpResponse) -> HttpResponse:
    # Read by django.middleware.csp.ContentSecurityPolicyMiddleware (per response, so a
    # changed storage address in settings is picked up).
    response._csp_config = team_csp()
    return response


def static_files() -> list[str]:
    """The app's static files, as the URLs the page loads them from."""
    names = sorted(
        path.relative_to(STATIC_DIR).as_posix()
        for path in STATIC_DIR.rglob("*")
        if path.is_file() and path.suffix in STATIC_SUFFIXES
    )
    return [static(f"team/{name}") for name in names]


def _fingerprint() -> str:
    # The page carries the help number and the map's tile address.
    digest = hashlib.sha256(f"{settings.TEAM_HELP_PHONE}|{map_tiles()}".encode())
    files = [
        (f"static/{path.relative_to(STATIC_DIR).as_posix()}", path)
        for path in sorted(STATIC_DIR.rglob("*"))
        if path.is_file()
    ]
    for name, path in [*files, ("team.html", SHELL_TEMPLATE), ("team_sw.js", WORKER_SOURCE)]:
        digest.update(name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


@cache
def _cached_fingerprint() -> str:
    return _fingerprint()


def app_version() -> str:
    """Changes whenever a file of the app changes, so phones fetch the new files once. With
    DEBUG on (laptops) it is worked out on every request, because the files change while the
    server runs."""
    return _fingerprint() if settings.DEBUG else _cached_fingerprint()


@require_GET
@ensure_csrf_cookie
def team_app(request: HttpRequest) -> HttpResponse:
    context = {
        "version": app_version(),
        "help_phone": settings.TEAM_HELP_PHONE,
        "tiles": map_tiles(),
    }
    return _with_csp(render(request, "capture/team.html", context))


@require_GET
def team_service_worker(request: HttpRequest) -> HttpResponse:
    precache = ["/team/", *static_files()]
    source = (
        WORKER_SOURCE.read_text(encoding="utf-8")
        .replace('"__VERSION__"', json.dumps(app_version()))
        .replace('"__PRECACHE__"', json.dumps(precache))
    )
    response = HttpResponse(source, content_type="text/javascript; charset=utf-8")
    # The browser must check for a new worker on every visit, never trust a cached one.
    response["Cache-Control"] = "no-cache"
    return _with_csp(response)


@require_GET
def team_manifest(request: HttpRequest) -> JsonResponse:
    manifest = {
        "name": "To-Let team",
        "short_name": "To-Let team",
        "start_url": "/team/",
        "scope": "/team/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#ffffff",
        "theme_color": "#0b57d0",
        "icons": [
            {"src": static("team/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("team/icon-512.png"), "sizes": "512x512", "type": "image/png"},
        ],
    }
    response = JsonResponse(manifest, content_type="application/manifest+json")
    return response
