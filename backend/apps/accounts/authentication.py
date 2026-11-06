"""DRF authentication for the mobile app: `Authorization: Bearer <access token>` (ADR-0003)."""

from __future__ import annotations

from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from apps.accounts import tokens


class AppTokenAuthentication(BaseAuthentication):
    """Finds the app session of a bearer access token. Listed first in settings, so a request
    without any login gets 401 + `WWW-Authenticate: Bearer` (the app then refreshes)."""

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != b"bearer":
            return None  # not a bearer token: let the session cookie try
        if len(parts) != 2:
            raise AuthenticationFailed("Invalid Authorization header. Use: Bearer <token>.")
        try:
            token = parts[1].decode("ascii")
        except UnicodeDecodeError as exc:
            raise AuthenticationFailed("Invalid token.") from exc
        session = tokens.session_for_access_token(token)
        if session is None or not session.user.is_active:
            raise AuthenticationFailed("Invalid or expired token.")
        return session.user, session

    def authenticate_header(self, request) -> str:
        return 'Bearer realm="api"'
