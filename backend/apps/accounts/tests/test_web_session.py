"""Website login: the Django session cookie, protected against CSRF (ADR-0003)."""

import pytest
from django.conf import settings
from rest_framework.test import APIClient

from apps.accounts.models import AppSession
from apps.accounts.tests.utils import (
    PHONE_E164,
    ask_code,
    csrf_header,
    give_csrf_cookie,
    url,
    verify,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def browser():
    """A client that, like a real browser, gets no CSRF exemption."""
    return APIClient(enforce_csrf_checks=True)


def test_web_login_needs_the_csrf_token_and_keeps_the_code_until_then(browser):
    ask_code(browser)

    refused = verify(browser, client="web")  # no CSRF cookie or header

    assert refused.status_code == 403
    assert "CSRF" in refused.json()["detail"]
    give_csrf_cookie(browser)
    assert verify(browser, client="web").status_code == 200


def test_web_login_sets_a_session_cookie_that_opens_the_api(browser):
    give_csrf_cookie(browser)
    ask_code(browser)

    response = verify(browser, client="web")

    assert response.status_code == 200
    assert "access_token" not in response.json()
    assert settings.SESSION_COOKIE_NAME in response.cookies
    assert browser.get(url("me")).json()["phone"] == PHONE_E164
    assert not AppSession.objects.exists()


def test_web_login_gives_a_new_session_id(browser):
    # A session id planted before login (session fixation) must not survive it.
    give_csrf_cookie(browser)
    planted = browser.session.session_key
    ask_code(browser)

    verify(browser, client="web")

    assert browser.cookies[settings.SESSION_COOKIE_NAME].value != planted


def test_web_logout_needs_csrf_and_then_ends_the_session(browser):
    give_csrf_cookie(browser)
    ask_code(browser)
    verify(browser, client="web")

    assert browser.post(url("logout")).status_code == 403  # no CSRF header
    assert browser.post(url("logout"), **csrf_header(browser)).status_code == 200
    assert browser.get(url("me")).status_code == 401
