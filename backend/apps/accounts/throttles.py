"""Rate limits per client IP for the login endpoints (DRF throttles, ADR-0003).

The IP address is only a short-lived cache key; it is never stored in the database.
The per-phone limits live in apps/accounts/otp_login.py. Rates: settings.REST_FRAMEWORK
["DEFAULT_THROTTLE_RATES"]. NUM_PROXIES must match the real proxy setup (settings.py).
"""

from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured
from rest_framework.settings import api_settings
from rest_framework.throttling import SimpleRateThrottle


class IpRateThrottle(SimpleRateThrottle):
    def get_rate(self) -> str:
        # DRF reads the rates once at import time; reading them here lets settings changes
        # (and tests) take effect.
        try:
            return api_settings.DEFAULT_THROTTLE_RATES[self.scope]
        except KeyError as exc:
            raise ImproperlyConfigured(
                f"No throttle rate set for the {self.scope!r} scope."
            ) from exc

    def get_cache_key(self, request, view) -> str:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class OtpRequestThrottle(IpRateThrottle):
    scope = "otp_request"


class OtpVerifyThrottle(IpRateThrottle):
    scope = "otp_verify"


class TokenRefreshThrottle(IpRateThrottle):
    scope = "token_refresh"
