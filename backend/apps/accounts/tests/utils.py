"""Helpers for the login tests. TEST DATA ONLY (fake phone numbers)."""

from __future__ import annotations

from django.conf import settings
from django.middleware.csrf import get_token
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts.otp import MemoryOtpSender

PHONE = "98765 43210"
PHONE_E164 = "+919876543210"
OTHER_PHONE = "91234 56789"


def url(name: str) -> str:
    return reverse(f"accounts:{name}")


def ask_code(api, phone: str = PHONE, **extra):
    return api.post(url("otp-request"), {"phone": phone, **extra})


def last_code() -> str:
    return MemoryOtpSender.outbox[-1].code


def wrong(code: str) -> str:
    """A different 6-digit code."""
    return f"{(int(code) + 1) % 1_000_000:06d}"


def verify(api, phone: str = PHONE, code: str | None = None, **extra):
    body = {
        "phone": phone,
        "code": code or last_code(),
        "privacy_notice_version": settings.PRIVACY_NOTICE_VERSION,
        **extra,
    }
    return api.post(url("otp-verify"), body, **csrf_header(api))


def app_login(api, phone: str = PHONE) -> dict:
    """Log in as the app would; return the token response."""
    assert ask_code(api, phone).status_code == 200
    response = verify(api, phone)
    assert response.status_code == 200, response.json()
    return response.json()


def bearer(token: str) -> dict:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def give_csrf_cookie(api) -> None:
    """Give a browser-like client a valid CSRF cookie, as a page of our website would."""
    request = RequestFactory().get("/")
    get_token(request)
    api.cookies[settings.CSRF_COOKIE_NAME] = request.META["CSRF_COOKIE"]


def csrf_header(api) -> dict:
    """Send the CSRF cookie's value back in a header, as our web pages will (if one is set)."""
    cookie = api.cookies.get(settings.CSRF_COOKIE_NAME)
    return {"HTTP_X_CSRFTOKEN": cookie.value} if cookie else {}
