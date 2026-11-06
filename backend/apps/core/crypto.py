"""Encryption and keyed hashing for personal data (ADR-0002).

- encrypt / decrypt: Fernet (AES-128-CBC + HMAC-SHA256, from the `cryptography` library)
  through MultiFernet, so keys can be rotated: the FIRST key encrypts, EVERY key decrypts.
- pii_hash: HMAC-SHA256 with a separate secret, for exact-match lookups (find a phone number
  without decrypting every row). Without the secret the hash cannot be brute-forced offline,
  even though there are only about 10 billion phone numbers.

Secrets come from settings (environment variables). Each secret is stretched into a proper
32-byte key with HKDF, so any long random string from scripts/make_env.py works.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_ENCRYPTION_PURPOSE = b"tolet:pii-encryption:v1"
_HASH_PURPOSE = b"tolet:pii-hash:v1"


class DecryptionError(Exception):
    """A stored value could not be decrypted with any configured key."""


def _derive_key(secret: str, purpose: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=purpose).derive(
        secret.encode()
    )


@lru_cache(maxsize=8)
def _cipher(secrets: tuple[str, ...]) -> MultiFernet:
    if not secrets:
        raise ImproperlyConfigured("PII_ENCRYPTION_KEYS must contain at least one key.")
    keys = [base64.urlsafe_b64encode(_derive_key(s, _ENCRYPTION_PURPOSE)) for s in secrets]
    return MultiFernet([Fernet(key) for key in keys])


@lru_cache(maxsize=8)
def _hash_key(secret: str) -> bytes:
    if not secret:
        raise ImproperlyConfigured("PII_HASH_KEY must be set.")
    return _derive_key(secret, _HASH_PURPOSE)


def encrypt(plaintext: str) -> str:
    """Return a random-looking token. The same input gives a different token every time."""
    return _cipher(tuple(settings.PII_ENCRYPTION_KEYS)).encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _cipher(tuple(settings.PII_ENCRYPTION_KEYS)).decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError(
            "Could not decrypt a stored value: check PII_ENCRYPTION_KEYS (was a key removed?)."
        ) from exc


def pii_hash(value: str) -> str:
    """Return a 64-character keyed fingerprint. The same input always gives the same output."""
    return hmac.new(_hash_key(settings.PII_HASH_KEY), value.encode(), hashlib.sha256).hexdigest()
