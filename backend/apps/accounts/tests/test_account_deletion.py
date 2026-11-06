"""Account deletion anonymises the person (P3-I03 acceptance; data-model-v1 §4.1)."""

import pytest
from django.db import connection
from rest_framework.test import APIClient

from apps.accounts.models import AppSession, OtpChallenge, User
from apps.accounts.tests.utils import (
    PHONE,
    app_login,
    ask_code,
    bearer,
    csrf_header,
    give_csrf_cookie,
    url,
    verify,
)
from apps.listings.tests.factories import make_lister
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = pytest.mark.django_db


def delete_me(api, token: str | None = None, **body):
    headers = bearer(token) if token else csrf_header(api)
    return api.post(url("me-delete"), body, **headers)


def me_status(api, token: str) -> int:
    return api.get(url("me"), **bearer(token)).status_code


@pytest.mark.parametrize("body", [{}, {"confirm": False}, {"confirm": "maybe"}])
def test_deletion_needs_an_explicit_confirmation(api, body):
    tokens = app_login(api)

    response = delete_me(api, tokens["access_token"], **body)

    assert response.status_code == 400
    assert User.objects.get().is_active


def test_deletion_erases_personal_data_and_keeps_the_consent_proof(api, no_cooldown):
    tokens = app_login(api)
    app_login(api)  # a second device
    user = User.objects.get()
    user.first_name, user.email = "Asha", "asha@example.com"
    user.save()
    owner_profile = make_lister(user=user)
    withdrawn_earlier = ConsentRecord.objects.create(
        user=user,
        purpose=ConsentPurpose.PRIVACY_NOTICE,
        method=ConsentMethod.IN_APP,
        notice_version="dev-old",
    )
    withdrawn_earlier.withdraw()
    earlier_withdrawal = withdrawn_earlier.withdrawn_at

    response = delete_me(api, tokens["access_token"], confirm=True)

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.phone is None
    assert user.phone_hash is None
    assert user.username.startswith("deleted-")
    assert (user.first_name, user.last_name, user.email) == ("", "", "")
    assert not user.has_usable_password()
    assert not user.is_active
    assert user.last_login is None
    assert user.deleted_at is not None
    with connection.cursor() as cursor:
        cursor.execute("SELECT phone, phone_hash FROM accounts_user WHERE id = %s", [user.pk])
        assert cursor.fetchone() == (None, None)
    # Consent records stay as proof, no longer active; an earlier withdrawal keeps its date.
    assert ConsentRecord.objects.filter(user=user).count() == 2
    assert not ConsentRecord.objects.filter(user=user, withdrawn_at__isnull=True).exists()
    withdrawn_earlier.refresh_from_db()
    assert withdrawn_earlier.withdrawn_at == earlier_withdrawal
    # Login records are gone; the owner profile stays (own retention) but is unlinked.
    assert not AppSession.objects.exists()
    assert not OtpChallenge.objects.exists()
    owner_profile.refresh_from_db()
    assert owner_profile.user is None
    assert me_status(api, tokens["access_token"]) == 401


def test_the_same_phone_can_sign_up_again_as_a_new_account(api, no_cooldown):
    first = app_login(api)
    delete_me(api, first["access_token"], confirm=True)

    again = app_login(api)

    assert again["new_account"] is True
    assert User.objects.count() == 2
    assert User.objects.filter(deleted_at__isnull=False).count() == 1


def test_web_deletion_also_ends_the_session():
    browser = APIClient(enforce_csrf_checks=True)
    give_csrf_cookie(browser)
    ask_code(browser, PHONE)
    assert verify(browser, client="web").status_code == 200

    assert delete_me(browser, confirm=True).status_code == 200
    assert browser.get(url("me")).status_code == 401


def test_staff_accounts_cannot_delete_themselves_here(api):
    staff = User.objects.create_user(username="ops2", password="x" * 12, is_staff=True)
    api.force_authenticate(user=staff)

    response = api.post(url("me-delete"), {"confirm": True})

    assert response.status_code == 403
    assert response.json()["error"] == "staff_account"
    staff.refresh_from_db()
    assert staff.is_active
    assert staff.deleted_at is None


def test_deletion_needs_a_login(api):
    assert api.post(url("me-delete"), {"confirm": True}).status_code == 401
