"""The login lifetime lock (task P3-I12, ADR-0003 §4): wrong codes in a row, across codes and
days, lock a phone until staff unlock it. The limit is small here (3) so the tests stay short;
the daily limits are raised so they don't stop the count first."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone

from apps.accounts import login_lock
from apps.accounts.models import LoginLock, OtpChallenge, User
from apps.accounts.otp import MemoryOtpSender
from apps.accounts.retention import purge_auth_records, purge_idle_login_counts
from apps.accounts.tests.utils import (
    OTHER_PHONE,
    PHONE,
    ask_code,
    last_code,
    verify,
    wrong,
)
from apps.core.models import AuditLog, PhoneHashMixin
from apps.ops.roles import OPS_ADMIN, REVIEWER
from apps.ops.tests.factories import make_staff
from config import settings as project_settings

pytestmark = pytest.mark.django_db

LIMIT = 3
LOCKED = "otp_login_locked"


@pytest.fixture(autouse=True)
def small_limit(settings, no_cooldown):
    settings.OTP_MAX_CONSECUTIVE_FAILURES = LIMIT
    settings.OTP_MAX_FAILURES_PER_PHONE_PER_DAY = 100
    settings.OTP_MAX_SENDS_PER_PHONE_PER_DAY = 100
    settings.OTP_MAX_ATTEMPTS_PER_CODE = 100


def wrong_codes(api, n: int, phone: str = PHONE) -> list:
    """Ask for a code, then type it wrong n times."""
    assert ask_code(api, phone).status_code == 200
    return [verify(api, phone, code=wrong(last_code())) for _ in range(n)]


def lock_of(phone: str = PHONE) -> LoginLock | None:
    return LoginLock.objects.filter(phone_hash=PhoneHashMixin.hash_for(phone)).first()


def staff_with(*permissions: str) -> User:
    user = make_staff()
    for name in permissions:
        app_label, codename = name.split(".")
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label=app_label, codename=codename)
        )
    return User.objects.get(pk=user.pk)


def test_the_limit_is_100_as_nist_allows():
    # The project's own value (the fixture above makes it small for the other tests).
    assert project_settings.OTP_MAX_CONSECUTIVE_FAILURES == 100


class TestTheLock:
    def test_wrong_codes_in_a_row_lock_the_phone(self, api):
        answers = wrong_codes(api, LIMIT)

        assert [a.json()["error"] for a in answers] == ["otp_wrong", "otp_wrong", LOCKED]
        assert answers[-1].status_code == 403
        assert lock_of().locked_at is not None

    def test_a_locked_phone_cannot_log_in_even_with_the_right_code(self, api):
        wrong_codes(api, LIMIT)

        right = verify(api)

        assert (right.status_code, right.json()["error"]) == (403, LOCKED)
        assert not User.objects.exists()

    def test_a_locked_phone_gets_no_new_codes_so_no_sms_is_paid(self, api):
        wrong_codes(api, LIMIT)
        sent = len(MemoryOtpSender.outbox)

        again = ask_code(api)

        assert (again.status_code, again.json()["error"]) == (403, LOCKED)
        assert len(MemoryOtpSender.outbox) == sent
        assert "call us" in again.json()["detail"]

    def test_another_phone_is_not_locked(self, api):
        wrong_codes(api, LIMIT)

        assert ask_code(api, OTHER_PHONE).status_code == 200
        assert lock_of(OTHER_PHONE) is None

    def test_the_count_survives_new_codes_and_new_days(self, api):
        wrong_codes(api, LIMIT - 1)
        # Two days later: the codes and the daily counts are gone...
        OtpChallenge.objects.update(
            created_at=timezone.now() - timedelta(days=2),
            expires_at=timezone.now() - timedelta(days=2),
        )
        purge_auth_records()
        assert not OtpChallenge.objects.exists()

        # ...but one more wrong code, on a new code, locks the phone.
        answers = wrong_codes(api, 1)

        assert answers[0].json()["error"] == LOCKED

    def test_a_right_code_starts_the_count_again(self, api):
        wrong_codes(api, LIMIT - 1)
        assert verify(api).status_code == 200
        assert lock_of() is None

        answers = wrong_codes(api, LIMIT - 1)

        assert [a.json()["error"] for a in answers] == ["otp_wrong"] * (LIMIT - 1)

    def test_refusals_that_check_no_code_do_not_count(self, api, settings):
        settings.OTP_MAX_FAILURES_PER_PHONE_PER_DAY = 2
        wrong_codes(api, 2)

        for _ in range(5):
            assert verify(api).json()["error"] == "otp_too_many_failures"

        assert lock_of().failures == 2
        assert lock_of().locked_at is None

    def test_the_lock_is_logged_with_the_count_but_never_the_phone(self, api):
        wrong_codes(api, LIMIT)

        row = AuditLog.objects.get(action="login.locked")
        assert row.actor is None  # the system
        assert row.changes == {"failures": LIMIT}
        assert (row.target_type, row.target_id) == ("accounts.loginlock", str(lock_of().pk))
        stored = json.dumps(
            [
                AuditLog.objects.filter(pk=row.pk).values().get(),
                LoginLock.objects.values().get(),
            ],
            default=str,
        )
        assert "9876543210" not in stored

    def test_the_lock_is_logged_once(self, api):
        wrong_codes(api, LIMIT)
        verify(api, code="000000")
        ask_code(api)

        assert AuditLog.objects.filter(action="login.locked").count() == 1


class TestStaffUnlock:
    url = reverse("admin:accounts_loginlock_changelist")

    def unlock(self, client, lock: LoginLock):
        return client.post(self.url, {"action": "unlock", "_selected_action": [lock.pk]})

    def test_staff_find_the_lock_by_the_callers_number_in_any_format(self, api, client):
        wrong_codes(api, LIMIT)
        wrong_codes(api, 1, OTHER_PHONE)
        client.force_login(make_staff(OPS_ADMIN))

        found = client.get(self.url, {"q": "+91 98765-43210"})
        other = client.get(self.url, {"q": OTHER_PHONE})

        assert list(found.context["cl"].result_list) == [lock_of()]
        assert list(other.context["cl"].result_list) == [lock_of(OTHER_PHONE)]

    def test_the_hash_itself_finds_nothing(self, api, client):
        wrong_codes(api, LIMIT)
        client.force_login(make_staff(OPS_ADMIN))

        for term in (lock_of().phone_hash[:12], "not a number"):
            assert not client.get(self.url, {"q": term}).context["cl"].result_list

    def test_an_ops_admin_unlocks_and_it_is_logged(self, api, client):
        wrong_codes(api, LIMIT)
        admin = make_staff(OPS_ADMIN)
        client.force_login(admin)

        self.unlock(client, lock_of())

        assert lock_of() is None
        row = AuditLog.objects.get(action="login.unlocked")
        assert (row.actor, row.changes) == (admin, {"failures": LIMIT})
        # The person can log in again, and the count starts from zero.
        assert ask_code(api).status_code == 200
        assert verify(api).status_code == 200

    def test_a_number_that_is_only_counting_is_not_touched(self, api, client):
        wrong_codes(api, 1)
        client.force_login(make_staff(OPS_ADMIN))

        self.unlock(client, lock_of())

        assert lock_of().failures == 1
        assert not AuditLog.objects.filter(action="login.unlocked").exists()

    def test_seeing_locks_is_not_enough_to_unlock(self, api, client):
        wrong_codes(api, LIMIT)
        client.force_login(staff_with("accounts.view_loginlock"))

        page = client.get(self.url)
        self.unlock(client, lock_of())

        assert page.status_code == 200
        assert b'value="unlock"' not in page.content
        assert lock_of().locked_at is not None
        assert not AuditLog.objects.filter(action="login.unlocked").exists()

    def test_a_reviewer_cannot_see_the_locks(self, client):
        client.force_login(make_staff(REVIEWER))

        assert client.get(self.url).status_code == 403

    def test_nobody_can_add_change_or_delete_a_lock_by_hand(self, api, admin_client):
        wrong_codes(api, LIMIT)
        lock = lock_of()

        assert admin_client.get(reverse("admin:accounts_loginlock_add")).status_code == 403
        admin_client.post(
            reverse("admin:accounts_loginlock_delete", args=[lock.pk]), {"post": "yes"}
        )
        assert lock_of() is not None


class TestRetention:
    def test_idle_counts_are_forgotten_after_90_days_but_locks_stay(self):
        now = timezone.now()
        for letter, idle_days in (("a", 91), ("b", 89)):
            LoginLock.objects.create(
                phone_hash=letter * 64, failures=2, updated_at=now - timedelta(days=idle_days)
            )
        LoginLock.objects.create(
            phone_hash="c" * 64,
            failures=LIMIT,
            locked_at=now - timedelta(days=400),
            updated_at=now - timedelta(days=400),
        )

        assert purge_idle_login_counts(now) == 1
        assert set(LoginLock.objects.values_list("phone_hash", flat=True)) == {
            "b" * 64,
            "c" * 64,
        }

    def test_the_service_unlock_ignores_rows_that_are_not_locked(self):
        counting = LoginLock.objects.create(phone_hash="d" * 64, failures=2)

        assert login_lock.unlock(LoginLock.objects.all(), by=None) == 0
        assert LoginLock.objects.filter(pk=counting.pk).exists()
