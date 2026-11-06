"""Phone-OTP login over the API (P3-I03 acceptance: happy path, failures, rate limits)."""

import hashlib
import logging
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import AppSession, OtpChallenge, User
from apps.accounts.otp import MemoryOtpSender, OtpDeliveryError
from apps.accounts.otp_login import hash_code
from apps.accounts.tests.utils import (
    OTHER_PHONE,
    PHONE,
    PHONE_E164,
    app_login,
    ask_code,
    last_code,
    verify,
    wrong,
)
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = pytest.mark.django_db


class FailingSender:
    """A provider that is down."""

    def send(self, *, phone: str, code: str, language: str) -> None:
        raise OtpDeliveryError("provider timed out")


def throttle_rates(settings, **rates):
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {**settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"], **rates},
    }


# --- Asking for a code ------------------------------------------------------------------


def test_asking_for_a_code_sends_it_and_stores_only_hashes(api):
    response = ask_code(api, "098765-43210", language="kn")

    assert response.status_code == 200
    assert response.json()["expires_in"] == 300
    assert response.json()["resend_after"] == 60
    sent = MemoryOtpSender.outbox[-1]
    assert (sent.phone, sent.language) == (PHONE_E164, "kn")
    assert len(sent.code) == 6
    assert sent.code.isdigit()
    challenge = OtpChallenge.objects.get()
    assert challenge.phone_hash == User.hash_for(PHONE)
    assert challenge.code_hash == hash_code(challenge.phone_hash, sent.code)
    assert challenge.code_hash != hashlib.sha256(sent.code.encode()).hexdigest()
    assert challenge.expires_at - challenge.created_at == timedelta(minutes=5)


def test_the_code_hash_needs_the_server_secret(settings):
    before = hash_code("some-phone-hash", "123456")
    settings.SECRET_KEY = "another-secret-" + "x" * 50

    assert hash_code("some-phone-hash", "123456") != before


@pytest.mark.parametrize("phone", ["12345", "abcdefghij", "+1 415 555 0100", "1234567890"])
def test_bad_phone_numbers_are_refused(api, phone):
    response = ask_code(api, phone)

    assert response.status_code == 400
    assert "phone" in response.json()
    assert MemoryOtpSender.outbox == []


def test_the_console_sender_logs_the_code_with_a_masked_phone(api, settings, caplog):
    settings.OTP_SENDER_BACKEND = "apps.accounts.otp.ConsoleOtpSender"

    with caplog.at_level(logging.WARNING, logger="apps.accounts.otp"):
        assert ask_code(api).status_code == 200

    assert "DEV ONLY - login code for +91 ••••••3210: " in caplog.text
    assert "9876543210" not in caplog.text


# --- Logging in -------------------------------------------------------------------------


def test_first_login_creates_the_account_and_records_privacy_consent(api, settings):
    body = app_login(api)

    assert body["new_account"] is True
    assert body["token_type"] == "Bearer"
    user = User.objects.get()
    assert user.phone == PHONE_E164
    assert user.username.startswith("u-")
    assert not user.has_usable_password()
    assert user.last_login is not None
    consent = ConsentRecord.objects.get(user=user)
    assert consent.purpose == ConsentPurpose.PRIVACY_NOTICE
    assert consent.method == ConsentMethod.IN_APP
    assert consent.notice_version == settings.PRIVACY_NOTICE_VERSION
    assert OtpChallenge.objects.get().used_at is not None


def test_next_login_finds_the_same_account_without_a_new_consent(api, no_cooldown):
    app_login(api)
    body = app_login(api, phone="+91 98765 43210")

    assert body["new_account"] is False
    assert User.objects.count() == 1
    assert ConsentRecord.objects.count() == 1
    assert AppSession.objects.count() == 2  # one per login (device)


def test_a_new_privacy_notice_version_is_recorded_when_accepted(api, settings, no_cooldown):
    app_login(api)
    settings.PRIVACY_NOTICE_VERSION = "dev-draft-1"
    app_login(api)

    versions = set(ConsentRecord.objects.values_list("notice_version", flat=True))
    assert versions == {"dev-draft-0", "dev-draft-1"}


def test_an_outdated_notice_version_is_refused_and_the_code_still_works(api, settings):
    ask_code(api)

    response = verify(api, privacy_notice_version="dev-old")

    assert response.status_code == 400
    assert response.json()["error"] == "privacy_notice_outdated"
    assert response.json()["privacy_notice_version"] == settings.PRIVACY_NOTICE_VERSION
    assert verify(api).status_code == 200


def test_a_missing_notice_version_or_bad_code_format_is_refused(api):
    ask_code(api)

    response = api.post("/api/v1/auth/otp/verify", {"phone": PHONE, "code": "12ab"}, format="json")

    assert response.status_code == 400
    assert set(response.json()) == {"code", "privacy_notice_version"}


# --- Wrong, expired and used codes ------------------------------------------------------


def test_a_wrong_code_counts_down_and_is_saved(api):
    ask_code(api)

    response = verify(api, code=wrong(last_code()))

    assert response.status_code == 400
    assert response.json()["error"] == "otp_wrong"
    assert response.json()["attempts_left"] == 4
    assert OtpChallenge.objects.get().failed_attempts == 1
    assert not User.objects.exists()


def test_after_five_wrong_tries_even_the_right_code_fails(api):
    ask_code(api)
    code = last_code()
    for _ in range(5):
        response = verify(api, code=wrong(code))

    assert response.json()["attempts_left"] == 0
    response = verify(api, code=code)
    assert response.status_code == 400
    assert response.json()["error"] == "otp_locked"
    assert not User.objects.exists()


def test_an_expired_code_is_refused(api):
    ask_code(api)
    OtpChallenge.objects.update(expires_at=timezone.now() - timedelta(seconds=1))

    response = verify(api)

    assert response.status_code == 400
    assert response.json()["error"] == "otp_invalid"


def test_a_code_works_only_once(api):
    ask_code(api)
    code = last_code()
    assert verify(api, code=code).status_code == 200

    response = verify(api, code=code)

    assert response.status_code == 400
    assert response.json()["error"] == "otp_invalid"
    assert AppSession.objects.count() == 1


def test_verifying_without_asking_first_is_refused(api):
    response = verify(api, code="123456")

    assert response.status_code == 400
    assert response.json()["error"] == "otp_invalid"


def test_only_the_newest_code_works(api, no_cooldown):
    ask_code(api)
    old_code = last_code()
    ask_code(api)
    new_code = last_code()
    if old_code == new_code:  # one chance in a million
        pytest.skip("both random codes were the same")

    assert verify(api, code=old_code).json()["error"] == "otp_wrong"
    assert verify(api, code=new_code).status_code == 200


# --- Limits per phone, per day and per IP -----------------------------------------------


def test_a_new_code_needs_a_one_minute_wait(api):
    ask_code(api)

    response = ask_code(api)

    assert response.status_code == 429
    assert response.json()["error"] == "otp_cooldown"
    assert 1 <= int(response["Retry-After"]) <= 60
    assert len(MemoryOtpSender.outbox) == 1


def test_codes_per_phone_per_day_are_capped(api, settings, no_cooldown):
    settings.OTP_MAX_SENDS_PER_PHONE_PER_DAY = 3
    for _ in range(3):
        assert ask_code(api).status_code == 200

    response = ask_code(api)

    assert response.status_code == 429
    assert response.json()["error"] == "otp_phone_limit"
    assert int(response["Retry-After"]) > 23 * 3600
    assert ask_code(api, OTHER_PHONE).status_code == 200


def test_wrong_codes_add_up_across_new_codes(api, settings, no_cooldown):
    # NIST SP 800-63B §3.1.3.2: a new code must not reset the wrong-try count.
    settings.OTP_MAX_FAILURES_PER_PHONE_PER_DAY = 3
    ask_code(api)
    verify(api, code=wrong(last_code()))
    verify(api, code=wrong(last_code()))
    ask_code(api)
    verify(api, code=wrong(last_code()))

    right_code = verify(api)
    new_code = ask_code(api)

    assert right_code.status_code == 429
    assert right_code.json()["error"] == "otp_too_many_failures"
    assert new_code.status_code == 429
    assert not User.objects.exists()


def test_the_daily_cap_for_all_phones_pauses_sending(api, settings, caplog):
    settings.OTP_MAX_SENDS_PER_DAY = 2
    assert ask_code(api, PHONE).status_code == 200
    assert ask_code(api, OTHER_PHONE).status_code == 200

    with caplog.at_level(logging.ERROR, logger="apps.accounts.otp_login"):
        response = ask_code(api, "99000 11223")

    assert response.status_code == 503
    assert response.json()["error"] == "otp_paused"
    assert len(MemoryOtpSender.outbox) == 2
    assert "OTP_MAX_SENDS_PER_DAY" in caplog.text


def test_codes_older_than_a_day_do_not_count(api, settings, no_cooldown):
    settings.OTP_MAX_SENDS_PER_PHONE_PER_DAY = 1
    ask_code(api)
    OtpChallenge.objects.update(created_at=timezone.now() - timedelta(days=1, seconds=1))

    assert ask_code(api).status_code == 200


def test_a_code_that_could_not_be_sent_is_not_counted(api, settings):
    settings.OTP_SENDER_BACKEND = f"{__name__}.FailingSender"

    response = ask_code(api)

    assert response.status_code == 503
    assert response.json()["error"] == "otp_not_sent"
    assert not OtpChallenge.objects.exists()
    settings.OTP_SENDER_BACKEND = "apps.accounts.otp.MemoryOtpSender"
    assert ask_code(api).status_code == 200  # no one-minute wait after a failed send


def test_code_requests_are_limited_per_ip_even_with_fake_forwarded_headers(api, settings):
    throttle_rates(settings, otp_request="3/hour")
    for phone in ("90000 00001", "90000 00002", "90000 00003"):
        assert ask_code(api, phone).status_code == 200

    plain = ask_code(api, "90000 00004")
    faked = api.post(
        "/api/v1/auth/otp/request",
        {"phone": "90000 00005"},
        format="json",
        HTTP_X_FORWARDED_FOR="203.0.113.7",
    )

    assert plain.status_code == 429
    assert "Retry-After" in plain
    assert faked.status_code == 429
    assert len(MemoryOtpSender.outbox) == 3


def test_verify_attempts_are_limited_per_ip(api, settings):
    throttle_rates(settings, otp_verify="2/hour")
    ask_code(api)
    verify(api, code=wrong(last_code()))
    verify(api, code=wrong(last_code()))

    assert verify(api).status_code == 429


# --- Accounts that may not use the phone login -------------------------------------------


def test_staff_cannot_log_in_with_a_phone_code(api):
    User.objects.create_user(username="ops1", password="x" * 12, phone=PHONE, is_staff=True)
    ask_code(api)

    response = verify(api)

    assert response.status_code == 403
    assert response.json()["error"] == "staff_account"
    assert not AppSession.objects.exists()


def test_a_disabled_account_cannot_log_in(api):
    User.objects.create_user(username="u-blocked", phone=PHONE, is_active=False)
    ask_code(api)

    response = verify(api)

    assert response.status_code == 403
    assert response.json()["error"] == "account_disabled"
    assert not AppSession.objects.exists()
