"""Login records are deleted after their retention period (ADR-0003)."""

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.models import AppSession, OtpChallenge, RevokeReason, User

pytestmark = pytest.mark.django_db


def make_challenge(age: timedelta) -> OtpChallenge:
    created = timezone.now() - age
    return OtpChallenge.objects.create(
        phone_hash="f" * 64,
        code_hash="0" * 64,
        created_at=created,
        expires_at=created + timedelta(minutes=5),
    )


def make_session(user, n: int, *, revoked_ago=None, refresh_expired_ago=None) -> AppSession:
    now = timezone.now()
    return AppSession.objects.create(
        user=user,
        access_token_hash=f"{n:064x}",
        access_expires_at=now,
        refresh_token_hash="r" * 64,
        refresh_expires_at=now - refresh_expired_ago if refresh_expired_ago else now,
        revoked_at=now - revoked_ago if revoked_ago else None,
        revoke_reason=RevokeReason.LOGOUT if revoked_ago else "",
    )


def test_purge_deletes_only_records_past_retention():
    user = User.objects.create_user(username="u-purge")
    make_challenge(timedelta(days=1, minutes=1))  # too old
    new_code = make_challenge(timedelta(hours=23))
    live = make_session(user, 1)
    recently_ended = make_session(user, 2, revoked_ago=timedelta(days=29))
    make_session(user, 3, revoked_ago=timedelta(days=31))  # too old
    make_session(user, 4, refresh_expired_ago=timedelta(days=31))  # too old
    out = StringIO()

    call_command("purge_auth_records", stdout=out)

    assert "Deleted 1 login codes, 2 ended app sessions and 0 idle wrong-code counts." in (
        out.getvalue()
    )
    assert set(OtpChallenge.objects.values_list("pk", flat=True)) == {new_code.pk}
    assert set(AppSession.objects.values_list("pk", flat=True)) == {live.pk, recently_ended.pk}
