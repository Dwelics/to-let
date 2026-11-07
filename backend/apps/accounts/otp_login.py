"""Phone-OTP login (ADR-0003): ask for a code, then verify it.

Limits (numbers live in settings, OTP_*):
- a 6-digit code from a secure random source, valid for 5 minutes, usable once;
- the database keeps only a keyed hash of the code, and only the phone's keyed hash;
- per phone: one code a minute; at most 10 codes and 10 wrong codes per rolling 24 hours
  (a new code does not reset the wrong-code count: NIST SP 800-63B §3.1.3.2);
- per code: 5 wrong tries, then it is dead;
- per phone, for life: 100 wrong codes in a row lock it until staff unlock it (NIST's cap;
  login_lock.py, P3-I12). A right code starts the count again;
- all phones together: a daily cap on codes sent (SMS cost cap, plan §13.1 rule 6);
- per client IP: DRF throttles on the API views (apps/accounts/throttles.py).

Errors are LoginError subclasses: an HTTP status, a machine-readable `code`, and a
plain-English message for people.
"""

from __future__ import annotations

import logging
import math
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import QuerySet, Sum
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.accounts import login_lock
from apps.accounts.models import OtpChallenge, User
from apps.accounts.otp import OtpDeliveryError, get_sender
from apps.core import crypto
from apps.core.ids import new_public_id
from apps.core.phone import normalize_indian_phone
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

logger = logging.getLogger(__name__)

CODE_DIGITS = 6
# The rolling window of every per-phone and all-phones limit.
WINDOW = timedelta(days=1)
_CODE_HASH_SALT = "apps.accounts.otp_login.code"
# Any fixed number: the first key of the PostgreSQL advisory locks taken here.
_LOCK_NAMESPACE = 7051


class LoginError(Exception):
    status = 400
    code = "login_error"
    message = "Login failed."

    def __init__(self, *, retry_after: int | None = None, **extra):
        super().__init__(self.message)
        self.retry_after = retry_after
        self.extra = extra


class CodeCooldownError(LoginError):
    status = 429
    code = "otp_cooldown"
    message = "Please wait a minute before asking for another code."


class PhoneDailyLimitError(LoginError):
    status = 429
    code = "otp_phone_limit"
    message = "Too many codes for this number today. Please try again later."


class TooManyFailuresError(LoginError):
    status = 429
    code = "otp_too_many_failures"
    message = "Too many wrong codes for this number. Please try again later."


class LoginLockedError(LoginError):
    status = 403
    code = "otp_login_locked"
    message = "This number is locked after too many wrong codes. Please call us to unlock it."


class SendingPausedError(LoginError):
    status = 503
    code = "otp_paused"
    message = "Login codes are paused for a while. Please try again later."


class DeliveryFailedError(LoginError):
    status = 503
    code = "otp_not_sent"
    message = "We could not send the code. Please try again."


class CodeInvalidError(LoginError):
    code = "otp_invalid"
    message = "This code has expired or was not requested. Ask for a new code."


class WrongCodeError(LoginError):
    code = "otp_wrong"
    message = "Wrong code."


class CodeLockedError(LoginError):
    code = "otp_locked"
    message = "Too many wrong tries for this code. Ask for a new code."


class NoticeOutdatedError(LoginError):
    code = "privacy_notice_outdated"
    message = "Please read and accept the current privacy notice."


class StaffAccountError(LoginError):
    status = 403
    code = "staff_account"
    message = "Staff accounts sign in to the admin with a password, not with a phone code."


class AccountDisabledError(LoginError):
    status = 403
    code = "account_disabled"
    message = "This account is disabled."


@dataclass(frozen=True)
class LoginResult:
    user: User
    created: bool  # True when this login made a new account


def new_code() -> str:
    """A 6-digit code from the operating system's secure random source."""
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"


def hash_code(phone_hash: str, code: str) -> str:
    """Keyed hash (HMAC-SHA256 with the server secret). There are only a million codes, so a
    plain hash could be reversed from a database dump; this one needs the secret too."""
    return salted_hmac(_CODE_HASH_SALT, f"{phone_hash}:{code}", algorithm="sha256").hexdigest()


def request_code(raw_phone: str, *, language: str = "en") -> OtpChallenge:
    """Make a new code for the phone and send it. Raises a LoginError when a limit applies."""
    phone = normalize_indian_phone(raw_phone)
    phone_hash = crypto.pii_hash(phone)
    now = timezone.now()
    with transaction.atomic():
        _lock_phone(phone_hash)
        if login_lock.is_locked(phone_hash):
            raise LoginLockedError  # no code, so no SMS is paid for
        recent = _recent_challenges(phone_hash, now)
        if error := _failure_limit_error(recent, now):
            raise error
        latest = recent.order_by("-created_at").first()
        if latest is not None:
            cooldown_ends = latest.created_at + timedelta(
                seconds=settings.OTP_RESEND_COOLDOWN_SECONDS
            )
            if cooldown_ends > now:
                raise CodeCooldownError(retry_after=_seconds_until(cooldown_ends, now))
        if recent.count() >= settings.OTP_MAX_SENDS_PER_PHONE_PER_DAY:
            oldest = recent.order_by("created_at").first()
            raise PhoneDailyLimitError(retry_after=_seconds_until(oldest.created_at + WINDOW, now))
        sent_today = OtpChallenge.objects.filter(created_at__gt=now - WINDOW).count()
        if sent_today >= settings.OTP_MAX_SENDS_PER_DAY:
            logger.error(
                "Login codes paused: the cap of %s codes per day was reached "
                "(OTP_MAX_SENDS_PER_DAY).",
                settings.OTP_MAX_SENDS_PER_DAY,
            )
            raise SendingPausedError

        code = new_code()
        challenge = OtpChallenge.objects.create(
            phone_hash=phone_hash,
            code_hash=hash_code(phone_hash, code),
            created_at=now,
            expires_at=now + timedelta(seconds=settings.OTP_CODE_TTL_SECONDS),
        )
        try:
            get_sender().send(phone=phone, code=code, language=language)
        except OtpDeliveryError as exc:
            # Raising rolls the transaction back, so an undelivered code does not count.
            logger.warning("Login code not delivered (challenge %s): %s", challenge.pk, exc)
            raise DeliveryFailedError from exc
    return challenge


def verify_code(raw_phone: str, code: str, *, privacy_notice_version: str) -> LoginResult:
    """Check the code and log the person in: find the account by phone, or create it.

    A wrong try is saved before the error is raised, so it counts towards the limits.
    """
    if privacy_notice_version != settings.PRIVACY_NOTICE_VERSION:
        raise NoticeOutdatedError(privacy_notice_version=settings.PRIVACY_NOTICE_VERSION)
    phone = normalize_indian_phone(raw_phone)
    phone_hash = crypto.pii_hash(phone)
    now = timezone.now()
    with transaction.atomic():
        error = _check_code(phone_hash, code, now)
        outcome = error or _log_in(phone, phone_hash, privacy_notice_version, now)
    # Raised only after the transaction is committed, so the saved wrong try is kept.
    if isinstance(outcome, LoginError):
        raise outcome
    return outcome


def _check_code(phone_hash: str, code: str, now: datetime) -> LoginError | None:
    _lock_phone(phone_hash)
    if login_lock.is_locked(phone_hash):
        return LoginLockedError()
    recent = _recent_challenges(phone_hash, now)
    if error := _failure_limit_error(recent, now):
        return error
    # Only the newest code counts: asking for a new code retires the older ones.
    challenge = recent.order_by("-created_at").first()
    if challenge is None or challenge.used_at is not None or challenge.expires_at <= now:
        return CodeInvalidError()
    if challenge.failed_attempts >= settings.OTP_MAX_ATTEMPTS_PER_CODE:
        return CodeLockedError()
    if not constant_time_compare(challenge.code_hash, hash_code(phone_hash, code)):
        challenge.failed_attempts += 1
        challenge.save(update_fields=["failed_attempts"])
        if login_lock.count_failure(phone_hash, now):
            return LoginLockedError()
        tries_left = settings.OTP_MAX_ATTEMPTS_PER_CODE - challenge.failed_attempts
        logger.info("Wrong login code (challenge %s, %s tries left)", challenge.pk, tries_left)
        return WrongCodeError(attempts_left=tries_left)
    challenge.used_at = now
    challenge.save(update_fields=["used_at"])
    login_lock.reset(phone_hash)
    return None


def _log_in(
    phone: str, phone_hash: str, notice_version: str, now: datetime
) -> LoginResult | LoginError:
    user = User.objects.filter(phone_hash=phone_hash).first()
    created = user is None
    if user is None:
        user = User(username=f"u-{new_public_id()}", phone=phone, last_login=now)
        user.set_unusable_password()
        user.save()
    elif user.is_staff or user.is_superuser:
        # Staff use the admin's password login: a phone code alone (SIM swap) must not open
        # the ops console.
        return StaffAccountError()
    elif not user.is_active:
        return AccountDisabledError()
    else:
        User.objects.filter(pk=user.pk).update(last_login=now)
        user.last_login = now
    _record_notice_acceptance(user, notice_version, now)
    return LoginResult(user=user, created=created)


def _record_notice_acceptance(user: User, version: str, now: datetime) -> None:
    """One consent record per notice version the person accepted (DPDP proof of consent)."""
    already = (
        user.consents.active()
        .filter(purpose=ConsentPurpose.PRIVACY_NOTICE, notice_version=version)
        .exists()
    )
    if not already:
        ConsentRecord.objects.create(
            user=user,
            purpose=ConsentPurpose.PRIVACY_NOTICE,
            method=ConsentMethod.IN_APP,
            notice_version=version,
            granted_at=now,
        )


def _lock_phone(phone_hash: str) -> None:
    """Hold a lock for this phone until the transaction ends. Parallel requests for one number
    then run one after another, so none can slip past the per-phone limits."""
    key = int(phone_hash[:8], 16) - 2**31  # fits PostgreSQL's 32-bit integer
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s::int, %s::int)", [_LOCK_NAMESPACE, key])


def _recent_challenges(phone_hash: str, now: datetime) -> QuerySet[OtpChallenge]:
    return OtpChallenge.objects.filter(phone_hash=phone_hash, created_at__gt=now - WINDOW)


def _failure_limit_error(
    recent: QuerySet[OtpChallenge], now: datetime
) -> TooManyFailuresError | None:
    failures = recent.aggregate(total=Sum("failed_attempts"))["total"] or 0
    if failures < settings.OTP_MAX_FAILURES_PER_PHONE_PER_DAY:
        return None
    first_failure = (
        recent.filter(failed_attempts__gt=0)
        .order_by("created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    return TooManyFailuresError(retry_after=_seconds_until(first_failure + WINDOW, now))


def _seconds_until(moment: datetime, now: datetime) -> int:
    return max(1, math.ceil((moment - now).total_seconds()))
