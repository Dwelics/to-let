"""Field encryption and keyed hashing (ADR-0002)."""

import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.core import crypto

OLD_KEY = "old-key-" + "a" * 40
NEW_KEY = "new-key-" + "b" * 40


def test_encrypt_then_decrypt_returns_the_original():
    token = crypto.encrypt("+919876543210")

    assert token != "+919876543210"
    assert crypto.decrypt(token) == "+919876543210"


def test_the_same_input_gives_a_different_token_each_time():
    assert crypto.encrypt("same") != crypto.encrypt("same")


def test_key_rotation_first_key_encrypts_every_key_decrypts(settings):
    settings.PII_ENCRYPTION_KEYS = [OLD_KEY]
    old_token = crypto.encrypt("secret")

    settings.PII_ENCRYPTION_KEYS = [NEW_KEY, OLD_KEY]
    assert crypto.decrypt(old_token) == "secret"
    new_token = crypto.encrypt("secret")

    settings.PII_ENCRYPTION_KEYS = [NEW_KEY]
    assert crypto.decrypt(new_token) == "secret"
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(old_token)  # data still on the old key needs the old key


def test_hash_is_stable_and_depends_on_the_secret(settings):
    first = crypto.pii_hash("+919876543210")

    assert first == crypto.pii_hash("+919876543210")
    assert len(first) == 64

    settings.PII_HASH_KEY = "another-" + "c" * 40
    assert crypto.pii_hash("+919876543210") != first


def test_missing_encryption_keys_are_a_configuration_error(settings):
    settings.PII_ENCRYPTION_KEYS = []

    with pytest.raises(ImproperlyConfigured):
        crypto.encrypt("x")
