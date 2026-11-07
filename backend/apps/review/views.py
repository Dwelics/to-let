"""The simple review screen at /review/ (task P3-I11, the F5 designs).

One page that holds no data: it loads static/review/app.js, which talks to the review API
(apps/review/api.py). Reviewing needs the server anyway, so there is no offline mode and no
service worker. The screen shares the team app's parts (static/team: words, icons, styles).

Strict Content-Security-Policy like the team app's: our own scripts and styles only, nothing
inline. Photos and voice notes come as short-lived links to our storage, so that one other
address may show images and play sound; nothing may be sent anywhere but our own server.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.csp import CSP
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def review_csp() -> dict[str, list[str]]:
    storage = _origin(settings.S3_PUBLIC_ENDPOINT_URL)
    ours = [CSP.SELF, *([storage] if storage else [])]
    return {
        "default-src": [CSP.SELF],
        "script-src": [CSP.SELF],
        "style-src": [CSP.SELF],
        "img-src": [*ours, "data:"],
        # blob: the reviewer plays back the note they just spoke (P3-I17) before sending it.
        "media-src": [*ours, "blob:"],
        # Our storage: the spoken note goes there straight from the browser (ADR-0004).
        "connect-src": ours,
        "object-src": [CSP.NONE],
        "base-uri": [CSP.NONE],
        "form-action": [CSP.SELF],
        "frame-ancestors": [CSP.NONE],
    }


@require_GET
@ensure_csrf_cookie
def review_app(request: HttpRequest) -> HttpResponse:
    response = render(request, "review/review.html", {"help_phone": settings.TEAM_HELP_PHONE})
    # Read by django.middleware.csp.ContentSecurityPolicyMiddleware (per response).
    response._csp_config = review_csp()
    response["Cache-Control"] = "no-cache"
    return response
