"""Refuse unsafe settings when DJANGO_ENV=production.

Rule from plan §13.13: console/stub backends are for development only, and
production settings must refuse them. Whenever a dev-only backend is added
(WhatsApp stub in P4-I06, ...), add a check here and a test in tests/test_safety.py.
"""

from __future__ import annotations

MIN_SECRET_KEY_LENGTH = 50
MIN_SECRET_KEY_UNIQUE_CHARS = 5
MIN_PII_KEY_LENGTH = 32

# Django's email backends that never deliver real mail.
DEV_ONLY_MAILERS = {
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.locmem.EmailBackend",
    "django.core.mail.backends.filebased.EmailBackend",
    "django.core.mail.backends.dummy.EmailBackend",
}

# Login-code senders that never send a real SMS (apps/accounts/otp.py).
DEV_ONLY_OTP_SENDERS = {
    "apps.accounts.otp.ConsoleOtpSender",
    "apps.accounts.otp.MemoryOtpSender",
}

# Message senders that never deliver a real WhatsApp/SMS (apps/outbox/senders.py, P3-I08).
DEV_ONLY_OUTBOX_SENDERS = {
    "apps.outbox.senders.ConsoleSender",
    "apps.outbox.senders.MemorySender",
}

# Caches that break rate limits in production: local memory is per worker process (each
# worker counts separately); the dummy cache stores nothing, so nothing is ever limited.
UNSHARED_CACHES = {
    "django.core.cache.backends.locmem.LocMemCache",
    "django.core.cache.backends.dummy.DummyCache",
}

# Privacy-notice versions that are placeholders, not a published notice (P2-D08).
DRAFT_NOTICE_PREFIX = "dev-"


def production_problems(
    *,
    debug: bool,
    secret_key: str,
    allowed_hosts: list[str],
    s3_endpoint_url: str,
    s3_public_endpoint_url: str,
    s3_cors_allowed_origins: list[str],
    mailer_backends: list[str],
    pii_encryption_keys: list[str],
    pii_hash_key: str,
    otp_sender_backend: str,
    outbox_sender_backend: str,
    cache_backends: list[str],
    privacy_notice_version: str,
) -> list[str]:
    """Return a list of problems in plain words. An empty list means safe to start."""
    problems: list[str] = []

    if debug:
        problems.append("DJANGO_DEBUG must be false.")

    weak_secret = (
        len(secret_key) < MIN_SECRET_KEY_LENGTH
        or len(set(secret_key)) < MIN_SECRET_KEY_UNIQUE_CHARS
        or secret_key.startswith("django-insecure")
        or "change-me" in secret_key
    )
    if weak_secret:
        problems.append(
            "DJANGO_SECRET_KEY must be a unique random value of at least "
            f"{MIN_SECRET_KEY_LENGTH} characters."
        )

    if not allowed_hosts or "*" in allowed_hosts:
        problems.append("DJANGO_ALLOWED_HOSTS must list the real host names (no '*').")

    # Empty means the provider's default HTTPS endpoint (AWS S3). Anything else must be HTTPS,
    # which also rules out the local RustFS container (http://storage:9000).
    if s3_endpoint_url and not s3_endpoint_url.startswith("https://"):
        problems.append("S3_ENDPOINT_URL must use https:// (local dev storage is not allowed).")
    # Upload and photo links go to people's phones: never plain HTTP, never a laptop address.
    if s3_public_endpoint_url and not s3_public_endpoint_url.startswith("https://"):
        problems.append("S3_PUBLIC_ENDPOINT_URL must use https:// (links go to people's phones).")
    if any(_unsafe_web_origin(origin) for origin in s3_cors_allowed_origins):
        problems.append(
            "S3_CORS_ALLOWED_ORIGINS must list only the real https:// website origins "
            "(no '*', no localhost)."
        )

    if any(backend in DEV_ONLY_MAILERS for backend in mailer_backends):
        problems.append(
            "DJANGO_MAILER_BACKEND must be a real email service (console/locmem/file/dummy "
            "backends are dev-only)."
        )

    if not pii_encryption_keys or any(_weak_pii_key(key) for key in pii_encryption_keys):
        problems.append(
            "PII_ENCRYPTION_KEYS must hold random keys of at least "
            f"{MIN_PII_KEY_LENGTH} characters (ADR-0002)."
        )
    if _weak_pii_key(pii_hash_key):
        problems.append(
            f"PII_HASH_KEY must be a random key of at least {MIN_PII_KEY_LENGTH} characters."
        )

    if otp_sender_backend in DEV_ONLY_OTP_SENDERS:
        problems.append(
            "OTP_SENDER_BACKEND must be a real SMS/WhatsApp sender (the console and memory "
            "senders are dev-only)."
        )

    if outbox_sender_backend in DEV_ONLY_OUTBOX_SENDERS:
        problems.append(
            "OUTBOX_SENDER_BACKEND must be a real WhatsApp/SMS sender (the console and memory "
            "senders are dev-only)."
        )

    if not cache_backends or any(backend in UNSHARED_CACHES for backend in cache_backends):
        problems.append(
            "DJANGO_CACHE_BACKEND must be shared by all workers (for example DatabaseCache): "
            "local-memory and dummy caches break the rate limits."
        )

    if privacy_notice_version.startswith(DRAFT_NOTICE_PREFIX):
        problems.append(
            "PRIVACY_NOTICE_VERSION is a draft placeholder: publish the real privacy notice "
            "first (P2-D08)."
        )

    return problems


def _weak_pii_key(key: str) -> bool:
    return len(key) < MIN_PII_KEY_LENGTH or "change-me" in key


def _unsafe_web_origin(origin: str) -> bool:
    host = origin.removeprefix("https://").split(":")[0]
    return (
        not origin.startswith("https://")
        or "*" in origin
        or host in {"localhost", "127.0.0.1", "[::1]"}
    )
