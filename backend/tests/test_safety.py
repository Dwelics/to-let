import pytest

from config.dev_defaults import DEV_DEFAULTS, is_dev_default
from config.safety import SERVER_ENVS, server_problems, whatsapp_template_problems


def settings_values(**overrides):
    """Safe values for a production server; a demo server adds demo mode and its key."""
    values = {
        "debug": False,
        "secret_key": "a1B2c3D4e5" * 6,
        "allowed_hosts": ["tolet.example"],
        "postgres_password": "Pg7" + "hT4kW9mQ2x" * 3,
        "s3_endpoint_url": "https://account.r2.cloudflarestorage.com",
        "s3_public_endpoint_url": "https://account.r2.cloudflarestorage.com",
        "s3_cors_allowed_origins": ["https://tolet.example", "https://www.tolet.example"],
        "s3_access_key_id": "AkIdR4nd0m00000000aB",
        "s3_secret_access_key": "Sk" + "Lm3nO6pQ9r" * 4,
        "mailer_backends": ["django.core.mail.backends.smtp.EmailBackend"],
        "pii_encryption_keys": ["k1" + "Ab3dE6gH9j" * 4, "k0" + "Zy8xW5vU2t" * 4],
        "pii_hash_key": "hk" + "Qr7sT4uV1w" * 4,
        "otp_sender_backend": "apps.accounts.otp.Msg91OtpSender",
        "outbox_sender_backend": "apps.outbox.senders.WhatsAppCloudSender",
        "sender_settings": {
            "MSG91_AUTH_KEY": "msg91-key",
            "MSG91_OTP_TEMPLATE_ID": "otp-template",
            "WHATSAPP_PHONE_NUMBER_ID": "1234567890",
            "WHATSAPP_ACCESS_TOKEN": "meta-token",
            "WHATSAPP_OTP_TEMPLATE": "tolet_code",
            "WHATSAPP_TEMPLATES": {"owner.weekly_check": {"name": "weekly", "language": "en"}},
        },
        "cache_backends": ["django.core.cache.backends.db.DatabaseCache"],
        "privacy_notice_version": "privacy-v1",
        "demo_mode": False,
        "demo_key": "",
    }
    values.update(overrides)
    return values


def demo_values(**overrides):
    """A public demo server: demo mode on, its key set, the dev senders and the draft notice."""
    return settings_values(
        **{
            "demo_mode": True,
            "demo_key": "Dk4" + "mP8qR2tV6x" * 2,
            "mailer_backends": ["django.core.mail.backends.console.EmailBackend"],
            "otp_sender_backend": "apps.demo.otp.DemoOtpSender",
            "outbox_sender_backend": "apps.outbox.senders.ConsoleSender",
            "privacy_notice_version": "dev-draft-0",
            "sender_settings": {},
            **overrides,
        }
    )


def test_safe_production_values_have_no_problems():
    assert server_problems("production", **settings_values()) == []


def test_safe_demo_values_have_no_problems():
    assert server_problems("demo", **demo_values()) == []


def test_only_servers_are_checked():
    with pytest.raises(ValueError, match="production and demo"):
        server_problems("dev", **settings_values())


@pytest.mark.parametrize("env", SERVER_ENVS)
def test_empty_s3_endpoint_means_the_aws_default_and_is_allowed(env):
    values = settings_values if env == "production" else demo_values

    assert server_problems(env, **values(s3_endpoint_url="")) == []


@pytest.mark.parametrize("env", SERVER_ENVS)
def test_no_browser_upload_origins_is_allowed(env):
    values = settings_values if env == "production" else demo_values

    assert server_problems(env, **values(s3_cors_allowed_origins=[])) == []


@pytest.mark.parametrize("env", SERVER_ENVS)
def test_the_servers_own_storage_container_is_allowed_behind_https(env):
    """The deploy kit (D-58): the server talks to http://storage:9000 inside Docker, phones
    reach the same storage over https through Caddy."""
    values = settings_values if env == "production" else demo_values
    kit = values(
        s3_endpoint_url="http://storage:9000",
        s3_public_endpoint_url="https://tolet.example",
        s3_cors_allowed_origins=["https://tolet.example"],
    )

    assert server_problems(env, **kit) == []


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://localhost:9000",  # the laptop
        "http://127.0.0.1:9000",
        "http://10.0.0.5:9000",  # an address, not a service of the server's own network
        "http://storage.example.com:9000",  # a host somewhere else, over plain HTTP
        "http://storage",  # no port: not the http://<service>:<port> form
        "ftp://storage:9000",
    ],
)
def test_plain_http_storage_outside_the_servers_own_network_is_refused(endpoint):
    values = settings_values(s3_endpoint_url=endpoint, s3_public_endpoint_url="https://t.example")

    problems = server_problems("production", **values)

    assert len(problems) == 1
    assert "S3_ENDPOINT_URL" in problems[0]


def test_the_storage_container_is_refused_when_phones_would_reach_it_over_http():
    values = settings_values(
        s3_endpoint_url="http://storage:9000", s3_public_endpoint_url="http://tolet.example"
    )

    problems = server_problems("production", **values)

    assert len(problems) == 2
    assert "S3_ENDPOINT_URL" in problems[0]
    assert "S3_PUBLIC_ENDPOINT_URL" in problems[1]


UNSAFE_ON_EVERY_SERVER = [
    ({"debug": True}, "DJANGO_DEBUG"),
    ({"secret_key": "too-short"}, "DJANGO_SECRET_KEY"),
    ({"secret_key": "a" * 60}, "DJANGO_SECRET_KEY"),
    ({"secret_key": "change-me" + "a1B2c3D4e5" * 6}, "DJANGO_SECRET_KEY"),
    ({"secret_key": "django-insecure-" + "a1B2c3D4e5" * 6}, "DJANGO_SECRET_KEY"),
    ({"allowed_hosts": []}, "DJANGO_ALLOWED_HOSTS"),
    ({"allowed_hosts": ["*"]}, "DJANGO_ALLOWED_HOSTS"),
    ({"postgres_password": ""}, "POSTGRES_PASSWORD"),
    ({"postgres_password": "change-me"}, "POSTGRES_PASSWORD"),
    ({"s3_access_key_id": "change-me"}, "S3_ACCESS_KEY_ID"),
    ({"s3_secret_access_key": ""}, "S3_SECRET_ACCESS_KEY"),
    ({"s3_endpoint_url": "http://localhost:9000"}, "S3_ENDPOINT_URL"),
    ({"s3_public_endpoint_url": "http://localhost:9000"}, "S3_PUBLIC_ENDPOINT_URL"),
    ({"s3_cors_allowed_origins": ["http://tolet.example"]}, "S3_CORS_ALLOWED_ORIGINS"),
    ({"s3_cors_allowed_origins": ["*"]}, "S3_CORS_ALLOWED_ORIGINS"),
    ({"s3_cors_allowed_origins": ["https://*.tolet.example"]}, "S3_CORS_ALLOWED_ORIGINS"),
    ({"s3_cors_allowed_origins": ["https://localhost:8000"]}, "S3_CORS_ALLOWED_ORIGINS"),
    ({"s3_cors_allowed_origins": ["https://127.0.0.1"]}, "S3_CORS_ALLOWED_ORIGINS"),
    ({"pii_encryption_keys": []}, "PII_ENCRYPTION_KEYS"),
    ({"pii_encryption_keys": ["too-short"]}, "PII_ENCRYPTION_KEYS"),
    ({"pii_encryption_keys": ["Ab3dE6gH9j" * 4, "change-me"]}, "PII_ENCRYPTION_KEYS"),
    ({"pii_hash_key": "change-me" + "x" * 40}, "PII_HASH_KEY"),
    ({"otp_sender_backend": "apps.accounts.otp.MemoryOtpSender"}, "OTP_SENDER_BACKEND"),
    ({"outbox_sender_backend": "apps.outbox.senders.MemorySender"}, "OUTBOX_SENDER_BACKEND"),
    (
        {"cache_backends": ["django.core.cache.backends.locmem.LocMemCache"]},
        "DJANGO_CACHE_BACKEND",
    ),
    (
        {"cache_backends": ["django.core.cache.backends.dummy.DummyCache"]},
        "DJANGO_CACHE_BACKEND",
    ),
]


@pytest.mark.parametrize(("overrides", "setting_named"), UNSAFE_ON_EVERY_SERVER)
def test_each_unsafe_value_is_reported_in_production(overrides, setting_named):
    problems = server_problems("production", **settings_values(**overrides))

    assert len(problems) == 1
    assert setting_named in problems[0]


@pytest.mark.parametrize(("overrides", "setting_named"), UNSAFE_ON_EVERY_SERVER)
def test_each_unsafe_value_is_reported_on_a_demo_server(overrides, setting_named):
    problems = server_problems("demo", **demo_values(**overrides))

    assert len(problems) == 1
    assert setting_named in problems[0]


@pytest.mark.parametrize(
    ("overrides", "setting_named"),
    [
        (
            {"mailer_backends": ["django.core.mail.backends.console.EmailBackend"]},
            "DJANGO_MAILER_BACKEND",
        ),
        ({"otp_sender_backend": "apps.accounts.otp.ConsoleOtpSender"}, "OTP_SENDER_BACKEND"),
        ({"otp_sender_backend": "apps.demo.otp.DemoOtpSender"}, "OTP_SENDER_BACKEND"),
        (
            {"outbox_sender_backend": "apps.outbox.senders.ConsoleSender"},
            "OUTBOX_SENDER_BACKEND",
        ),
        ({"privacy_notice_version": "dev-draft-0"}, "PRIVACY_NOTICE_VERSION"),
        ({"demo_mode": True}, "TOLET_DEMO"),
    ],
)
def test_production_refuses_what_only_laptops_and_demo_servers_may_use(overrides, setting_named):
    problems = server_problems("production", **settings_values(**overrides))

    assert len(problems) == 1
    assert setting_named in problems[0]


@pytest.mark.parametrize(
    ("overrides", "setting_named"),
    [
        ({"demo_mode": False}, "TOLET_DEMO"),
        ({"demo_key": ""}, "DEMO_KEY"),
        ({"demo_key": "short-key"}, "DEMO_KEY"),
        ({"demo_key": "a" * 20}, "DEMO_KEY"),
        ({"demo_key": "change-me-change-me"}, "DEMO_KEY"),
    ],
)
def test_a_demo_server_needs_demo_mode_and_its_key(overrides, setting_named):
    problems = server_problems("demo", **demo_values(**overrides))

    assert len(problems) == 1
    assert setting_named in problems[0]


def test_a_demo_server_may_use_the_console_senders_the_demo_sender_and_the_draft_notice():
    values = demo_values(otp_sender_backend="apps.accounts.otp.ConsoleOtpSender")

    assert server_problems("demo", **values) == []


@pytest.mark.parametrize("env", SERVER_ENVS)
@pytest.mark.parametrize(
    ("backend_setting", "backend", "missing"),
    [
        ("otp_sender_backend", "apps.accounts.otp.Msg91OtpSender", "MSG91_AUTH_KEY"),
        ("otp_sender_backend", "apps.accounts.otp.WhatsAppOtpSender", "WHATSAPP_OTP_TEMPLATE"),
        ("outbox_sender_backend", "apps.outbox.senders.WhatsAppCloudSender", "WHATSAPP_TEMPLATES"),
    ],
)
def test_a_real_sender_without_its_keys_is_refused(env, backend_setting, backend, missing):
    values = settings_values if env == "production" else demo_values
    keys = {
        "MSG91_AUTH_KEY": "k",
        "MSG91_OTP_TEMPLATE_ID": "t",
        "WHATSAPP_PHONE_NUMBER_ID": "1",
        "WHATSAPP_ACCESS_TOKEN": "t",
        "WHATSAPP_OTP_TEMPLATE": "code",
        "WHATSAPP_TEMPLATES": {"x": {"name": "x", "language": "en"}},
    }
    keys[missing] = {} if missing == "WHATSAPP_TEMPLATES" else ""

    problems = server_problems(env, **values(**{backend_setting: backend, "sender_settings": keys}))

    assert len(problems) == 1
    assert backend in problems[0]
    assert missing in problems[0]


@pytest.mark.parametrize("env", SERVER_ENVS)
@pytest.mark.parametrize(
    ("setting", "overrides"),
    [
        ("DJANGO_SECRET_KEY", {"secret_key": DEV_DEFAULTS["DJANGO_SECRET_KEY"]}),
        ("PII_ENCRYPTION_KEYS", {"pii_encryption_keys": [DEV_DEFAULTS["PII_ENCRYPTION_KEYS"]]}),
        ("PII_HASH_KEY", {"pii_hash_key": DEV_DEFAULTS["PII_HASH_KEY"]}),
        ("POSTGRES_PASSWORD", {"postgres_password": DEV_DEFAULTS["POSTGRES_PASSWORD"]}),
        ("S3_ACCESS_KEY_ID", {"s3_access_key_id": DEV_DEFAULTS["S3_ACCESS_KEY_ID"]}),
        ("S3_SECRET_ACCESS_KEY", {"s3_secret_access_key": DEV_DEFAULTS["S3_SECRET_ACCESS_KEY"]}),
    ],
)
def test_the_public_dev_defaults_are_refused_on_every_server(env, setting, overrides):
    values = settings_values if env == "production" else demo_values

    problems = server_problems(env, **values(**overrides))

    assert len(problems) == 1
    assert setting in problems[0]
    assert "dev-only" in problems[0]


def test_every_dev_default_is_recognised_wherever_it_is_used():
    for value in DEV_DEFAULTS.values():
        assert is_dev_default(value)
    # Another setting's dev value, or one made from it, is still a dev value.
    assert is_dev_default("x" + DEV_DEFAULTS["PII_HASH_KEY"])
    assert is_dev_default("my-DEV-ONLY-password")
    assert not is_dev_default("Lm3nO6pQ9r" * 4)


def test_whatsapp_templates_are_checked():
    assert whatsapp_template_problems({}) == []
    assert (
        whatsapp_template_problems(
            {
                "a": {"name": "a_tpl", "language": "en"},
                "b": {"name": "b_tpl", "language": {"en": "en_US", "kn": "kn"}, "params": ["x"]},
            }
        )
        == []
    )
    assert whatsapp_template_problems(["a"]) != []
    for spec in (
        "a_tpl",
        {"language": "en"},
        {"name": "", "language": "en"},
        {"name": "a_tpl"},
        {"name": "a_tpl", "language": {}},
        {"name": "a_tpl", "language": {"en": ""}},
        {"name": "a_tpl", "language": "en", "params": "x"},
        {"name": "a_tpl", "language": "en", "params": [1]},
    ):
        problems = whatsapp_template_problems({"key": spec})
        assert len(problems) == 1, spec
        assert "WHATSAPP_TEMPLATES['key']" in problems[0]
