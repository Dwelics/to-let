"""Refuse unsafe settings on a server: DJANGO_ENV=production or demo (ADR-0010 D-55).

Rule from plan §13.13: console/stub backends are for development only, and production settings
must refuse them. Whenever a dev-only backend is added, add a check here and a test in
tests/test_safety.py.

- production: the real pilot. Everything below.
- demo: a public showcase server. The same HTTPS rules and strong secrets, but the dev message
  senders are allowed (nobody gets a real SMS or WhatsApp; the demo shows the phone code on
  screen), the privacy notice may be the draft, demo mode must be on and the demo key set.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from config.dev_defaults import is_dev_default

SERVER_ENVS = ("production", "demo")

MIN_SECRET_KEY_LENGTH = 50
MIN_SECRET_KEY_UNIQUE_CHARS = 5
MIN_PII_KEY_LENGTH = 32
MIN_DEMO_KEY_LENGTH = 16

# Django's email backends that never deliver real mail.
DEV_ONLY_MAILERS = {
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.locmem.EmailBackend",
    "django.core.mail.backends.filebased.EmailBackend",
    "django.core.mail.backends.dummy.EmailBackend",
}

# Login-code senders that never send a real SMS (apps/accounts/otp.py; the demo's own sender
# keeps the code to show it on screen, apps/demo/otp.py).
DEV_ONLY_OTP_SENDERS = {
    "apps.accounts.otp.ConsoleOtpSender",
    "apps.accounts.otp.MemoryOtpSender",
    "apps.demo.otp.DemoOtpSender",
}

# Message senders that never deliver a real WhatsApp/SMS (apps/outbox/senders.py, P3-I08).
DEV_ONLY_OUTBOX_SENDERS = {
    "apps.outbox.senders.ConsoleSender",
    "apps.outbox.senders.MemorySender",
}

# For tests only, even on a demo server: they keep every message in memory, for ever.
TEST_ONLY_SENDERS = {
    "apps.accounts.otp.MemoryOtpSender",
    "apps.outbox.senders.MemorySender",
}

# The settings each real sender needs (D-59). A server with that sender refuses to start
# without them, instead of failing at the first message.
SENDER_KEYS = {
    "apps.accounts.otp.Msg91OtpSender": ("MSG91_AUTH_KEY", "MSG91_OTP_TEMPLATE_ID"),
    "apps.accounts.otp.WhatsAppOtpSender": (
        "WHATSAPP_PHONE_NUMBER_ID",
        "WHATSAPP_ACCESS_TOKEN",
        "WHATSAPP_OTP_TEMPLATE",
    ),
    "apps.outbox.senders.WhatsAppCloudSender": (
        "WHATSAPP_PHONE_NUMBER_ID",
        "WHATSAPP_ACCESS_TOKEN",
        "WHATSAPP_TEMPLATES",
    ),
}

# Caches that break rate limits on a server: local memory is per worker process (each
# worker counts separately); the dummy cache stores nothing, so nothing is ever limited.
UNSHARED_CACHES = {
    "django.core.cache.backends.locmem.LocMemCache",
    "django.core.cache.backends.dummy.DummyCache",
}

# Privacy-notice versions that are placeholders, not a published notice (P2-D08).
DRAFT_NOTICE_PREFIX = "dev-"

# A host name inside the server's own Docker network: one word, like "storage".
_SERVICE_NAME = re.compile(r"^[a-z][a-z0-9-]*$")


def server_problems(
    env: str,
    *,
    debug: bool,
    secret_key: str,
    allowed_hosts: list[str],
    postgres_password: str,
    s3_endpoint_url: str,
    s3_public_endpoint_url: str,
    s3_cors_allowed_origins: list[str],
    s3_access_key_id: str,
    s3_secret_access_key: str,
    mailer_backends: list[str],
    pii_encryption_keys: list[str],
    pii_hash_key: str,
    otp_sender_backend: str,
    outbox_sender_backend: str,
    sender_settings: dict[str, object],
    cache_backends: list[str],
    privacy_notice_version: str,
    demo_mode: bool,
    demo_key: str,
) -> list[str]:
    """Return the problems of DJANGO_ENV=`env` ("production" or "demo") in plain words.
    An empty list means safe to start."""
    if env not in SERVER_ENVS:
        raise ValueError(f"Only {' and '.join(SERVER_ENVS)} are checked, not {env!r}.")
    production = env == "production"
    problems: list[str] = []

    if debug:
        problems.append("DJANGO_DEBUG must be false.")

    if is_dev_default(secret_key):
        problems.append(_dev_default("DJANGO_SECRET_KEY"))
    elif (
        len(secret_key) < MIN_SECRET_KEY_LENGTH
        or len(set(secret_key)) < MIN_SECRET_KEY_UNIQUE_CHARS
        or secret_key.startswith("django-insecure")
        or "change-me" in secret_key
    ):
        problems.append(
            "DJANGO_SECRET_KEY must be a unique random value of at least "
            f"{MIN_SECRET_KEY_LENGTH} characters."
        )

    if not allowed_hosts or "*" in allowed_hosts:
        problems.append("DJANGO_ALLOWED_HOSTS must list the real host names (no '*').")

    for name, value in (
        ("POSTGRES_PASSWORD", postgres_password),
        ("S3_ACCESS_KEY_ID", s3_access_key_id),
        ("S3_SECRET_ACCESS_KEY", s3_secret_access_key),
    ):
        if is_dev_default(value):
            problems.append(_dev_default(name))
        elif not value or "change-me" in value:
            problems.append(f"{name} must be a random value.")

    # Upload and photo links go to people's phones: never plain HTTP, never a laptop address.
    public_https = s3_public_endpoint_url.startswith("https://")
    # Empty means the provider's default HTTPS endpoint (AWS S3). Otherwise HTTPS, or the
    # server's own storage container (http://storage:9000) when phones reach it over HTTPS
    # through the web server in front (scripts/deploy, D-58). Never the laptop's.
    if (
        s3_endpoint_url
        and not s3_endpoint_url.startswith("https://")
        and not (public_https and _internal_service_url(s3_endpoint_url))
    ):
        problems.append(
            "S3_ENDPOINT_URL must use https:// (or name the server's own storage container, "
            "like http://storage:9000, when S3_PUBLIC_ENDPOINT_URL is https://)."
        )
    if s3_public_endpoint_url and not public_https:
        problems.append("S3_PUBLIC_ENDPOINT_URL must use https:// (links go to people's phones).")
    if any(_unsafe_web_origin(origin) for origin in s3_cors_allowed_origins):
        problems.append(
            "S3_CORS_ALLOWED_ORIGINS must list only the real https:// website origins "
            "(no '*', no localhost)."
        )

    if production and any(backend in DEV_ONLY_MAILERS for backend in mailer_backends):
        problems.append(
            "DJANGO_MAILER_BACKEND must be a real email service (console/locmem/file/dummy "
            "backends are dev-only)."
        )

    if any(is_dev_default(key) for key in pii_encryption_keys):
        problems.append(_dev_default("PII_ENCRYPTION_KEYS"))
    elif not pii_encryption_keys or any(_weak_pii_key(key) for key in pii_encryption_keys):
        problems.append(
            "PII_ENCRYPTION_KEYS must hold random keys of at least "
            f"{MIN_PII_KEY_LENGTH} characters (ADR-0002)."
        )
    if is_dev_default(pii_hash_key):
        problems.append(_dev_default("PII_HASH_KEY"))
    elif _weak_pii_key(pii_hash_key):
        problems.append(
            f"PII_HASH_KEY must be a random key of at least {MIN_PII_KEY_LENGTH} characters."
        )

    # Production: a real provider. Demo: no real messages, but nothing kept in memory.
    refused_otp = DEV_ONLY_OTP_SENDERS if production else TEST_ONLY_SENDERS
    refused_outbox = DEV_ONLY_OUTBOX_SENDERS if production else TEST_ONLY_SENDERS
    if otp_sender_backend in refused_otp:
        problems.append(
            "OTP_SENDER_BACKEND must be a real SMS/WhatsApp sender (the console, memory and "
            "demo senders are dev-only)."
            if production
            else "OTP_SENDER_BACKEND must not be the memory sender (tests only)."
        )
    if outbox_sender_backend in refused_outbox:
        problems.append(
            "OUTBOX_SENDER_BACKEND must be a real WhatsApp/SMS sender (the console and memory "
            "senders are dev-only)."
            if production
            else "OUTBOX_SENDER_BACKEND must not be the memory sender (tests only)."
        )
    for setting, backend in (
        ("OTP_SENDER_BACKEND", otp_sender_backend),
        ("OUTBOX_SENDER_BACKEND", outbox_sender_backend),
    ):
        missing = [key for key in SENDER_KEYS.get(backend, ()) if not sender_settings.get(key)]
        if missing:
            problems.append(f"{setting} {backend} needs {', '.join(missing)}.")

    if not cache_backends or any(backend in UNSHARED_CACHES for backend in cache_backends):
        problems.append(
            "DJANGO_CACHE_BACKEND must be shared by all workers (for example DatabaseCache): "
            "local-memory and dummy caches break the rate limits."
        )

    if production and privacy_notice_version.startswith(DRAFT_NOTICE_PREFIX):
        problems.append(
            "PRIVACY_NOTICE_VERSION is a draft placeholder: publish the real privacy notice "
            "first (P2-D08)."
        )

    if production and demo_mode:
        problems.append(
            "TOLET_DEMO must be off in production: sample homes and one-tap sign-in are for "
            "laptops and demo servers (D-55)."
        )
    if not production and not demo_mode:
        problems.append("TOLET_DEMO must be 1 on a demo server (DJANGO_ENV=demo).")
    if not production and (
        len(demo_key) < MIN_DEMO_KEY_LENGTH
        or len(set(demo_key)) < MIN_SECRET_KEY_UNIQUE_CHARS
        or "change-me" in demo_key
    ):
        problems.append(
            f"DEMO_KEY must be at least {MIN_DEMO_KEY_LENGTH} random characters on a demo "
            "server: the one-tap staff sign-in asks for it (D-55)."
        )

    return problems


def whatsapp_template_problems(templates: object) -> list[str]:
    """Check WHATSAPP_TEMPLATES: our outbox template key -> the approved WhatsApp template,
    {"name": "...", "language": "en" or {"en": "en", "kn": "kn"}, "params": ["name", ...]}
    ("params" is optional: the template's {{1}}, {{2}}, ... in order). apps/outbox/senders.py."""
    if not isinstance(templates, dict):
        return ["WHATSAPP_TEMPLATES must be a JSON object: our template key -> its WhatsApp one."]
    problems = []
    for key, spec in templates.items():
        language = spec.get("language") if isinstance(spec, dict) else None
        params = spec.get("params", []) if isinstance(spec, dict) else None
        valid = (
            isinstance(spec, dict)
            and isinstance(spec.get("name"), str)
            and bool(spec["name"])
            and (
                (isinstance(language, str) and bool(language))
                or (
                    isinstance(language, dict)
                    and bool(language)
                    and all(isinstance(code, str) and code for code in language.values())
                )
            )
            and isinstance(params, list)
            and all(isinstance(param, str) for param in params)
        )
        if not valid:
            problems.append(
                f'WHATSAPP_TEMPLATES[{key!r}] needs a "name" and a "language" (and '
                'optionally "params", a list of our placeholder names).'
            )
    return problems


def _dev_default(name: str) -> str:
    return (
        f"{name} is a public dev-only value: set a random one "
        "(python scripts/deploy/setup.py writes them)."
    )


def _weak_pii_key(key: str) -> bool:
    return len(key) < MIN_PII_KEY_LENGTH or "change-me" in key


def _internal_service_url(url: str) -> bool:
    """http://<a Docker service name>:<port>, reached only inside the server's own network."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "http"
        and port is not None
        and bool(_SERVICE_NAME.match(host))
        and host != "localhost"
    )


def _unsafe_web_origin(origin: str) -> bool:
    host = origin.removeprefix("https://").split(":")[0]
    return (
        not origin.startswith("https://")
        or "*" in origin
        or host in {"localhost", "127.0.0.1", "[::1]"}
    )
