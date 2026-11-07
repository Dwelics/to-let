import pytest

from config.safety import production_problems


def settings_values(**overrides):
    values = {
        "debug": False,
        "secret_key": "a1B2c3D4e5" * 6,
        "allowed_hosts": ["tolet.example"],
        "s3_endpoint_url": "https://account.r2.cloudflarestorage.com",
        "s3_public_endpoint_url": "https://account.r2.cloudflarestorage.com",
        "s3_cors_allowed_origins": ["https://tolet.example", "https://www.tolet.example"],
        "mailer_backends": ["django.core.mail.backends.smtp.EmailBackend"],
        "pii_encryption_keys": ["k1" + "Ab3dE6gH9j" * 4, "k0" + "Zy8xW5vU2t" * 4],
        "pii_hash_key": "hk" + "Qr7sT4uV1w" * 4,
        # A real SMS sender does not exist yet; any non-dev path stands in for it here.
        "otp_sender_backend": "apps.accounts.sms.DltSmsSender",
        # The same for messages (P3-I08): any non-dev path stands in for a real provider.
        "outbox_sender_backend": "apps.outbox.whatsapp.CloudApiSender",
        "cache_backends": ["django.core.cache.backends.db.DatabaseCache"],
        "privacy_notice_version": "privacy-v1",
    }
    values.update(overrides)
    return values


def test_safe_production_values_have_no_problems():
    assert production_problems(**settings_values()) == []


def test_empty_s3_endpoint_means_the_aws_default_and_is_allowed():
    assert production_problems(**settings_values(s3_endpoint_url="")) == []


def test_no_browser_upload_origins_is_allowed():
    assert production_problems(**settings_values(s3_cors_allowed_origins=[])) == []


@pytest.mark.parametrize(
    ("overrides", "setting_named"),
    [
        ({"debug": True}, "DJANGO_DEBUG"),
        ({"secret_key": "too-short"}, "DJANGO_SECRET_KEY"),
        ({"secret_key": "a" * 60}, "DJANGO_SECRET_KEY"),
        ({"secret_key": "change-me" + "a1B2c3D4e5" * 6}, "DJANGO_SECRET_KEY"),
        ({"secret_key": "django-insecure-" + "a1B2c3D4e5" * 6}, "DJANGO_SECRET_KEY"),
        ({"allowed_hosts": []}, "DJANGO_ALLOWED_HOSTS"),
        ({"allowed_hosts": ["*"]}, "DJANGO_ALLOWED_HOSTS"),
        ({"s3_endpoint_url": "http://storage:9000"}, "S3_ENDPOINT_URL"),
        ({"s3_public_endpoint_url": "http://localhost:9000"}, "S3_PUBLIC_ENDPOINT_URL"),
        ({"s3_cors_allowed_origins": ["http://tolet.example"]}, "S3_CORS_ALLOWED_ORIGINS"),
        ({"s3_cors_allowed_origins": ["*"]}, "S3_CORS_ALLOWED_ORIGINS"),
        ({"s3_cors_allowed_origins": ["https://*.tolet.example"]}, "S3_CORS_ALLOWED_ORIGINS"),
        ({"s3_cors_allowed_origins": ["https://localhost:8000"]}, "S3_CORS_ALLOWED_ORIGINS"),
        ({"s3_cors_allowed_origins": ["https://127.0.0.1"]}, "S3_CORS_ALLOWED_ORIGINS"),
        (
            {"mailer_backends": ["django.core.mail.backends.console.EmailBackend"]},
            "DJANGO_MAILER_BACKEND",
        ),
        ({"pii_encryption_keys": []}, "PII_ENCRYPTION_KEYS"),
        ({"pii_encryption_keys": ["too-short"]}, "PII_ENCRYPTION_KEYS"),
        ({"pii_encryption_keys": ["Ab3dE6gH9j" * 4, "change-me"]}, "PII_ENCRYPTION_KEYS"),
        ({"pii_hash_key": "change-me" + "x" * 40}, "PII_HASH_KEY"),
        ({"otp_sender_backend": "apps.accounts.otp.ConsoleOtpSender"}, "OTP_SENDER_BACKEND"),
        ({"otp_sender_backend": "apps.accounts.otp.MemoryOtpSender"}, "OTP_SENDER_BACKEND"),
        (
            {"outbox_sender_backend": "apps.outbox.senders.ConsoleSender"},
            "OUTBOX_SENDER_BACKEND",
        ),
        (
            {"outbox_sender_backend": "apps.outbox.senders.MemorySender"},
            "OUTBOX_SENDER_BACKEND",
        ),
        (
            {"cache_backends": ["django.core.cache.backends.locmem.LocMemCache"]},
            "DJANGO_CACHE_BACKEND",
        ),
        (
            {"cache_backends": ["django.core.cache.backends.dummy.DummyCache"]},
            "DJANGO_CACHE_BACKEND",
        ),
        ({"privacy_notice_version": "dev-draft-0"}, "PRIVACY_NOTICE_VERSION"),
    ],
)
def test_each_unsafe_value_is_reported(overrides, setting_named):
    problems = production_problems(**settings_values(**overrides))

    assert len(problems) == 1
    assert setting_named in problems[0]
