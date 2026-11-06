"""App tokens: short-lived access token + rotating refresh token (ADR-0003, RFC 9700)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import AppSession, RevokeReason
from apps.accounts.tests.utils import PHONE_E164, app_login, bearer, url
from apps.accounts.tokens import token_hash

pytestmark = pytest.mark.django_db


def me(api, token: str):
    return api.get(url("me"), **bearer(token))


def refresh(api, refresh_token: str):
    return api.post(url("token-refresh"), {"refresh_token": refresh_token})


def test_the_access_token_opens_the_api(api):
    tokens = app_login(api)

    response = me(api, tokens["access_token"])

    assert response.status_code == 200
    assert response.json()["phone"] == PHONE_E164
    assert response.json()["preferred_language"] == "en"
    assert tokens["expires_in"] == 3600
    assert tokens["refresh_expires_in"] == 30 * 24 * 3600


@pytest.mark.parametrize(
    "authorization", [None, "Bearer", "Bearer tla_not-a-real-token", "Bearer a b", "Token abc"]
)
def test_no_or_bad_token_gets_401_with_a_bearer_challenge(api, authorization):
    headers = {"HTTP_AUTHORIZATION": authorization} if authorization else {}

    response = api.get(url("me"), **headers)

    assert response.status_code == 401
    assert response["WWW-Authenticate"] == 'Bearer realm="api"'


def test_tokens_are_stored_only_as_hashes(api):
    tokens = app_login(api)

    session = AppSession.objects.get()
    stored = [session.access_token_hash, session.refresh_token_hash, session.previous_refresh_hash]
    assert session.access_token_hash == token_hash(tokens["access_token"])
    assert session.refresh_token_hash == token_hash(tokens["refresh_token"])
    assert tokens["access_token"] not in stored
    assert tokens["refresh_token"] not in stored


def test_the_access_token_expires(api):
    tokens = app_login(api)
    AppSession.objects.update(access_expires_at=timezone.now() - timedelta(seconds=1))

    assert me(api, tokens["access_token"]).status_code == 401


def test_refresh_gives_a_new_pair_and_retires_the_old_access_token(api):
    old = app_login(api)

    response = refresh(api, old["refresh_token"])

    assert response.status_code == 200
    new = response.json()
    assert new["access_token"] != old["access_token"]
    assert new["refresh_token"] != old["refresh_token"]
    assert me(api, new["access_token"]).status_code == 200
    assert me(api, old["access_token"]).status_code == 401
    assert AppSession.objects.get().refreshed_at is not None


def test_a_reused_old_refresh_token_revokes_the_whole_session(api, settings):
    settings.APP_REFRESH_RETRY_GRACE_SECONDS = 0
    first = app_login(api)
    second = refresh(api, first["refresh_token"]).json()
    AppSession.objects.update(refreshed_at=timezone.now() - timedelta(seconds=5))

    response = refresh(api, first["refresh_token"])  # a copied token comes back

    assert response.status_code == 401
    assert response.json()["error"] == "refresh_invalid"
    session = AppSession.objects.get()
    assert session.revoke_reason == RevokeReason.REFRESH_REUSE
    assert refresh(api, second["refresh_token"]).status_code == 401
    assert me(api, second["access_token"]).status_code == 401


def test_a_token_two_rotations_old_is_also_caught(api):
    first = app_login(api)
    second = refresh(api, first["refresh_token"]).json()
    third = refresh(api, second["refresh_token"]).json()

    assert refresh(api, first["refresh_token"]).status_code == 401

    assert AppSession.objects.get().revoked_at is not None
    assert me(api, third["access_token"]).status_code == 401


def test_a_retry_with_the_same_refresh_token_right_away_works(api):
    # The phone sent a refresh, but our reply got lost on a weak network.
    first = app_login(api)
    lost = refresh(api, first["refresh_token"]).json()

    retry = refresh(api, first["refresh_token"])

    assert retry.status_code == 200
    assert me(api, retry.json()["access_token"]).status_code == 200
    assert me(api, lost["access_token"]).status_code == 401
    assert AppSession.objects.get().revoked_at is None


def test_an_unused_refresh_token_expires(api):
    tokens = app_login(api)
    AppSession.objects.update(refresh_expires_at=timezone.now() - timedelta(seconds=1))

    assert refresh(api, tokens["refresh_token"]).status_code == 401
    assert AppSession.objects.get().revoked_at is None  # expired, not a theft signal


@pytest.mark.parametrize(
    "bad_token", ["abc", "tlr_", "tlr_short.x", "tlr_abcdefghjk", "tlr_ABCDEFGHJK.x", "tla_x.y"]
)
def test_malformed_refresh_tokens_are_refused_without_harm(api, bad_token):
    tokens = app_login(api)

    assert refresh(api, bad_token).status_code == 401
    assert me(api, tokens["access_token"]).status_code == 200


def test_logout_ends_only_this_device(api, no_cooldown):
    phone_a = app_login(api)
    phone_b = app_login(api)

    response = api.post(url("logout"), **bearer(phone_a["access_token"]))

    assert response.status_code == 200
    assert me(api, phone_a["access_token"]).status_code == 401
    assert refresh(api, phone_a["refresh_token"]).status_code == 401
    assert me(api, phone_b["access_token"]).status_code == 200
    revoked = AppSession.objects.get(revoked_at__isnull=False)
    assert revoked.revoke_reason == RevokeReason.LOGOUT


def test_tokens_of_a_disabled_account_stop_working(api, django_user_model):
    tokens = app_login(api)
    django_user_model.objects.update(is_active=False)

    assert me(api, tokens["access_token"]).status_code == 401
    assert refresh(api, tokens["refresh_token"]).status_code == 401
