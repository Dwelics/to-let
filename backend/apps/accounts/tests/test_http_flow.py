"""The whole login flow over real HTTP against a running server: P3-I03's "manual curl"
check, automated. It runs on pytest's temporary test database only."""

import json
import urllib.error
import urllib.request

import pytest
from django.conf import settings as django_settings

from apps.accounts.otp import MemoryOtpSender

pytestmark = pytest.mark.django_db(transaction=True)

PHONE = "98450 12345"


def call(method: str, address: str, body: dict | None = None, token: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(address, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read())


def log_in(api: str) -> dict:
    status, _ = call("POST", f"{api}/auth/otp/request", {"phone": PHONE})
    assert status == 200
    status, tokens = call(
        "POST",
        f"{api}/auth/otp/verify",
        {
            "phone": PHONE,
            "code": MemoryOtpSender.outbox[-1].code,
            "privacy_notice_version": django_settings.PRIVACY_NOTICE_VERSION,
        },
    )
    assert status == 200, tokens
    return tokens


def test_login_refresh_logout_and_deletion_over_http(live_server, settings):
    settings.OTP_RESEND_COOLDOWN_SECONDS = 0
    api = f"{live_server.url}/api/v1"

    first = log_in(api)
    status, me = call("GET", f"{api}/me", token=first["access_token"])
    assert (status, me["phone"]) == (200, "+919845012345")

    status, renewed = call(
        "POST", f"{api}/auth/token/refresh", {"refresh_token": first["refresh_token"]}
    )
    assert status == 200
    assert call("GET", f"{api}/me", token=first["access_token"])[0] == 401
    assert call("POST", f"{api}/auth/logout", {}, token=renewed["access_token"])[0] == 200
    assert call("GET", f"{api}/me", token=renewed["access_token"])[0] == 401

    second = log_in(api)
    assert second["new_account"] is False
    status, deleted = call(
        "POST", f"{api}/me/delete", {"confirm": True}, token=second["access_token"]
    )
    assert status == 200, deleted
    assert call("GET", f"{api}/me", token=second["access_token"])[0] == 401
    assert log_in(api)["new_account"] is True
