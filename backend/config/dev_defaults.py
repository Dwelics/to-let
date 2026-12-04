"""The public dev-only values a laptop runs with when there is no .env (ADR-0010 D-56).

docker-compose.yml falls back to these (`${NAME:-value}`), so `docker compose up` needs no setup.
Everyone can read them here, so they protect nothing: production and the demo server refuse
every one of them (config/safety.py). tests/test_dev_defaults.py checks that docker-compose.yml
uses exactly these values. Own secrets on a laptop: python scripts/make_env.py.
"""

from __future__ import annotations

# The setting's environment variable -> its public dev-only value.
DEV_DEFAULTS: dict[str, str] = {
    "DJANGO_SECRET_KEY": "dev-only-django-secret-key-not-a-secret-never-on-a-server",
    "PII_ENCRYPTION_KEYS": "dev-only-pii-encryption-key-not-a-secret",
    "PII_HASH_KEY": "dev-only-pii-hash-key-not-a-secret-00000",
    "POSTGRES_PASSWORD": "dev-only-db-password-not-a-secret",
    "S3_ACCESS_KEY_ID": "devonlyaccesskey0000",
    "S3_SECRET_ACCESS_KEY": "dev-only-storage-secret-not-a-secret",
}

# Every value above says so; a value with this mark is never a real secret.
DEV_ONLY_MARKS = ("dev-only", "devonly")


def is_dev_default(value: str) -> bool:
    """True for a public dev-only value (or one made from it), anywhere it is used."""
    lowered = value.lower()
    return value in DEV_DEFAULTS.values() or any(mark in lowered for mark in DEV_ONLY_MARKS)
