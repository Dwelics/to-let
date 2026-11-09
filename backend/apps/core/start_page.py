"""The start page at `/` on a developer's laptop: one link for each kind of person.

Nothing lived at `/`, so opening http://localhost:8000/ showed Django's "Page not found" debug
page with its list of URL patterns. This page links the field team's app, the review screen,
the back office and the homes seekers may see (a home's page, P4-I01), and shows how to make a
staff account.

It answers only while DEBUG is on. Production refuses DEBUG (config/safety.py), so there this
address stays a plain 404 until the seeker website's search (P4-I02) takes it, and the back office's
real address (DJANGO_ADMIN_URL) is never printed. A developer's page, not a user screen:
English only, no copy-deck words (D-36 covers what seekers, owners and the team see).
"""

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.csp import CSP
from django.views.decorators.http import require_GET

from apps.listings.models import Listing

# Our own stylesheet and nothing else: no scripts, no inline styles, no frames, no forms.
START_PAGE_CSP: dict[str, list[str]] = {
    "default-src": [CSP.NONE],
    "style-src": [CSP.SELF],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.NONE],
    "frame-ancestors": [CSP.NONE],
}


@require_GET
def start_page(request: HttpRequest) -> HttpResponse:
    if not settings.DEBUG:
        raise Http404
    # A developer's laptop: link a few homes seekers may see today (the seeker website, P4-I01).
    homes = Listing.objects.for_seekers().order_by("-last_confirmed_at")[:5]
    response = render(request, "core/start.html", {"homes": homes})
    # Read by django.middleware.csp.ContentSecurityPolicyMiddleware.
    response._csp_config = START_PAGE_CSP
    return response
