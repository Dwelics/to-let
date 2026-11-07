from typing import ClassVar

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from apps.core.choices import Language
from apps.core.fields import EncryptedTextField
from apps.core.ids import new_public_id
from apps.core.models import PhoneHashMixin
from apps.core.phone import validate_indian_phone
from apps.core.pii import INTERNAL, PERSONAL, SENSITIVE, PrivacyClass


class User(PhoneHashMixin, AbstractUser):
    """The project's user model (custom from the first migration, ADR-0001 §4.8).

    Seekers and owners log in with a phone OTP (ADR-0003). Staff keep a username and password
    for the admin and cannot use the phone login. The phone is encrypted at rest; `phone_hash`
    finds it (ADR-0002). Deleting an account anonymises the row (apps/accounts/deletion.py).
    """

    phone = EncryptedTextField(
        null=True,
        blank=True,
        plaintext_max_length=20,
        validators=[validate_indian_phone],
        help_text="Saved as +91XXXXXXXXXX. Encrypted in the database.",
    )
    phone_hash = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    preferred_language = models.CharField(
        max_length=2, choices=Language.choices, default=Language.ENGLISH
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        help_text="When the person deleted the account. Their personal data was erased then.",
    )

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "password": SENSITIVE,
        "last_login": PERSONAL,
        "is_superuser": INTERNAL,
        "username": PERSONAL,
        "first_name": PERSONAL,
        "last_name": PERSONAL,
        "email": PERSONAL,
        "is_staff": INTERNAL,
        "is_active": INTERNAL,
        "date_joined": PERSONAL,
        "groups": INTERNAL,
        "user_permissions": INTERNAL,
        "phone": SENSITIVE,
        "phone_hash": PERSONAL,
        "preferred_language": PERSONAL,
        "deleted_at": INTERNAL,
    }

    class Meta(AbstractUser.Meta):
        # Staff roles (apps/ops/roles.py, P3-I07).
        permissions = (
            ("view_user_phone", "Can see users' full phone numbers"),
            ("manage_app_sessions", "Can end a user's app logins"),
        )


class OtpChallenge(models.Model):
    """One login code sent to one phone number (ADR-0003).

    Only a keyed hash of the code is stored, never the code, and only the phone's keyed hash,
    never the number. Rows are deleted after one day (`purge_auth_records`), the longest window
    any limit looks at.
    """

    phone_hash = models.CharField(max_length=64)
    code_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "phone_hash": PERSONAL,
        "code_hash": SENSITIVE,
        "created_at": INTERNAL,
        "expires_at": INTERNAL,
        "failed_attempts": INTERNAL,
        "used_at": INTERNAL,
    }

    class Meta:
        indexes = (
            models.Index(fields=["phone_hash", "created_at"], name="otp_phone_created_idx"),
            models.Index(fields=["created_at"], name="otp_created_idx"),
        )

    def __str__(self) -> str:
        state = "used" if self.used_at else "unused"
        return f"Login code {self.pk} ({state})"


class LoginLock(models.Model):
    """Wrong login codes in a row for one phone, and the lock after too many (P3-I12).

    NIST SP 800-63B allows at most 100 wrong tries in a row (ADR-0003 §4). This count, unlike
    the daily limits, survives new codes and new days: only a right code resets it (the row is
    deleted). At OTP_MAX_CONSECUTIVE_FAILURES the phone gets no codes and no logins until staff
    unlock it in the ops console (apps/accounts/login_lock.py). Only the phone's keyed hash is
    stored, never the number.
    """

    phone_hash = models.CharField(max_length=64, unique=True, editable=False)
    failures = models.PositiveIntegerField(
        default=0, help_text="Wrong codes in a row. A right code starts it again."
    )
    locked_at = models.DateTimeField(
        null=True, blank=True, help_text="When the login stopped. Empty = still counting."
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now, help_text="The last wrong code.")

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "phone_hash": PERSONAL,
        "failures": INTERNAL,
        "locked_at": INTERNAL,
        "created_at": INTERNAL,
        "updated_at": INTERNAL,
    }

    class Meta:
        verbose_name = "phone login lock"
        # Rows are written only by the login itself; staff can look and unlock.
        default_permissions = ("view",)
        permissions = (
            ("unlock_phone_login", "Can unlock a phone's login after too many wrong codes"),
        )

    def __str__(self) -> str:
        state = "locked" if self.locked_at else f"{self.failures} wrong in a row"
        return f"Phone login {self.pk} ({state})"


class RevokeReason(models.TextChoices):
    LOGOUT = "logout", "Logged out"
    REFRESH_REUSE = "refresh_reuse", "Old refresh token used again (copied token)"
    STAFF = "staff", "Revoked by staff"


class AppSession(models.Model):
    """One login from the mobile app on one device (ADR-0003).

    The app holds two random tokens; the database keeps only their SHA-256 hashes:
    - the access token goes with every API call and expires after an hour;
    - the refresh token gets a new pair of tokens. Each use replaces it (rotation, RFC 9700).
      An old refresh token coming back means it was copied, so the session is revoked.
    """

    public_id = models.CharField(max_length=12, unique=True, default=new_public_id, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="app_sessions"
    )
    access_token_hash = models.CharField(max_length=64, unique=True)
    access_expires_at = models.DateTimeField()
    refresh_token_hash = models.CharField(max_length=64)
    previous_refresh_hash = models.CharField(max_length=64, blank=True)
    refresh_expires_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)
    refreshed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.CharField(max_length=20, choices=RevokeReason.choices, blank=True)

    PRIVACY: ClassVar[dict[str, PrivacyClass]] = {
        "id": INTERNAL,
        "public_id": INTERNAL,
        "user": PERSONAL,
        "access_token_hash": SENSITIVE,
        "access_expires_at": INTERNAL,
        "refresh_token_hash": SENSITIVE,
        "previous_refresh_hash": SENSITIVE,
        "refresh_expires_at": INTERNAL,
        "created_at": PERSONAL,
        "refreshed_at": PERSONAL,
        "revoked_at": INTERNAL,
        "revoke_reason": INTERNAL,
    }

    def __str__(self) -> str:
        state = "revoked" if self.revoked_at else "active"
        return f"App session {self.public_id} ({state})"

    def revoke(self, reason: str, when=None) -> None:
        """End the session now: both of its tokens stop working."""
        self.revoked_at = when or timezone.now()
        self.revoke_reason = reason
        self.save(update_fields=["revoked_at", "revoke_reason"])
