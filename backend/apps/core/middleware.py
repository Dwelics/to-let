"""Middleware of our own (settings.MIDDLEWARE)."""

from __future__ import annotations

from django.utils.cache import add_never_cache_headers

API_PREFIX = "/api/"


class ApiNoStoreMiddleware:
    """Every JSON API answer gets `Cache-Control: no-store` unless its view set its own
    (task P3-T01). Many answers hold personal data (the person's phone, an owner's number, a
    draft); no browser or proxy may keep a copy (OWASP REST Security Cheat Sheet). A future
    public answer that may be cached says so itself."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith(API_PREFIX) and not response.has_header("Cache-Control"):
            add_never_cache_headers(response)
        return response
