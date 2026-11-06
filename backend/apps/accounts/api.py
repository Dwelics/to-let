"""Login and account API, under /api/v1/ (ADR-0003; contract: docs/data-model-v1.md §6).

POST auth/otp/request    send a login code (open, rate-limited)
POST auth/otp/verify     log in: app -> tokens; web -> session cookie (open, rate-limited)
POST auth/token/refresh  new token pair for the app (open, rate-limited)
POST auth/logout         end this login
GET  me                  the logged-in person's own details
POST me/delete           delete the account (anonymise; cannot be undone)
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth import login, logout
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import deletion, otp_login, tokens
from apps.accounts.models import AppSession
from apps.accounts.serializers import (
    DeleteAccountSerializer,
    OtpRequestSerializer,
    OtpVerifySerializer,
    TokenRefreshSerializer,
)
from apps.accounts.throttles import OtpRequestThrottle, OtpVerifyThrottle, TokenRefreshThrottle

BEARER_CHALLENGE = 'Bearer realm="api"'

# Error bodies: {"detail": <message for people>, "error": <stable code for programs>, ...}.
# ("error", not "code": a validation error is keyed by field name, and "code" is a field.)


def login_error_response(error: otp_login.LoginError) -> Response:
    body = {"detail": error.message, "error": error.code, **error.extra}
    headers = {}
    if error.retry_after is not None:
        body["retry_after"] = error.retry_after
        headers["Retry-After"] = str(error.retry_after)
    return Response(body, status=error.status, headers=headers)


class OtpRequestView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (OtpRequestThrottle,)

    def post(self, request: Request) -> Response:
        serializer = OtpRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            otp_login.request_code(
                serializer.validated_data["phone"], language=serializer.validated_data["language"]
            )
        except otp_login.LoginError as error:
            return login_error_response(error)
        return Response(
            {
                "detail": "Code sent.",
                "expires_in": settings.OTP_CODE_TTL_SECONDS,
                "resend_after": settings.OTP_RESEND_COOLDOWN_SECONDS,
                "privacy_notice_version": settings.PRIVACY_NOTICE_VERSION,
            }
        )


class OtpVerifyView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (OtpVerifyThrottle,)

    def post(self, request: Request) -> Response:
        serializer = OtpVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        web = data["client"] == OtpVerifySerializer.CLIENT_WEB
        if web:
            # Login CSRF: another website must not be able to log a visitor's browser into an
            # account of its choosing. Checked before the code is used up.
            SessionAuthentication().enforce_csrf(request)
        try:
            result = otp_login.verify_code(
                data["phone"], data["code"], privacy_notice_version=data["privacy_notice_version"]
            )
        except otp_login.LoginError as error:
            return login_error_response(error)
        if web:
            # New session id + new CSRF token (no session fixation).
            login(request._request, result.user)
            return Response({"detail": "Logged in.", "new_account": result.created})
        _session, issued = tokens.start_session(result.user)
        return Response({"detail": "Logged in.", "new_account": result.created, **issued.as_dict()})


class TokenRefreshView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (TokenRefreshThrottle,)

    def post(self, request: Request) -> Response:
        serializer = TokenRefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            issued = tokens.refresh_session(serializer.validated_data["refresh_token"])
        except tokens.InvalidRefreshTokenError:
            return Response(
                {"detail": "Please log in again.", "error": "refresh_invalid"},
                status=401,
                headers={"WWW-Authenticate": BEARER_CHALLENGE},
            )
        return Response(issued.as_dict())


class LogoutView(APIView):
    def post(self, request: Request) -> Response:
        if isinstance(request.auth, AppSession):
            tokens.end_session(request.auth)
        else:
            logout(request._request)
        return Response({"detail": "Logged out."})


class MeView(APIView):
    def get(self, request: Request) -> Response:
        user = request.user
        return Response(
            {
                "phone": user.phone,
                "preferred_language": user.preferred_language,
                "date_joined": user.date_joined,
            }
        )


class DeleteAccountView(APIView):
    def post(self, request: Request) -> Response:
        serializer = DeleteAccountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uses_session_cookie = not isinstance(request.auth, AppSession)
        try:
            deletion.delete_account(request.user)
        except deletion.StaffDeletionError:
            return Response(
                {"detail": "Staff accounts are removed by an admin.", "error": "staff_account"},
                status=403,
            )
        if uses_session_cookie:
            logout(request._request)
        return Response(
            {"detail": "Your account is deleted. Your phone number and other details are erased."}
        )
