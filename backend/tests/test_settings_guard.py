"""End to end: Django itself refuses to start with unsafe server settings (production, demo).

Runs `manage.py check` in a fresh process, because settings load only once per process.
Uses the dev environment variables from docker compose as the starting point.
"""

import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def run_manage_check(**env_overrides: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "manage.py", "check"],
        cwd=BACKEND_DIR,
        env={**os.environ, **env_overrides},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_dev_settings_pass_the_system_check():
    result = run_manage_check(DJANGO_ENV="dev")

    assert result.returncode == 0, result.stderr
    assert "System check identified no issues" in result.stdout


def test_production_refuses_debug_and_local_dev_storage():
    result = run_manage_check(
        DJANGO_ENV="production",
        DJANGO_DEBUG="true",
        TOLET_DEMO="0",
        S3_ENDPOINT_URL="http://storage:9000",
        # The dev ones (docker-compose.yml), whatever the laptop's .env says.
        S3_PUBLIC_ENDPOINT_URL="http://localhost:9000",
        S3_CORS_ALLOWED_ORIGINS="http://localhost:8000",
        DJANGO_MAILER_BACKEND="django.core.mail.backends.console.EmailBackend",
        OTP_SENDER_BACKEND="apps.accounts.otp.ConsoleOtpSender",
        OUTBOX_SENDER_BACKEND="apps.outbox.senders.ConsoleSender",
        DJANGO_CACHE_BACKEND="django.core.cache.backends.locmem.LocMemCache",
        PRIVACY_NOTICE_VERSION="dev-draft-0",
    )

    assert result.returncode != 0
    assert "Unsafe production settings" in result.stderr
    assert "DJANGO_DEBUG" in result.stderr
    assert "S3_ENDPOINT_URL" in result.stderr  # the storage container, but phones on http
    assert "S3_PUBLIC_ENDPOINT_URL" in result.stderr
    assert "S3_CORS_ALLOWED_ORIGINS" in result.stderr
    assert "DJANGO_MAILER_BACKEND" in result.stderr
    assert "OTP_SENDER_BACKEND" in result.stderr
    assert "OUTBOX_SENDER_BACKEND" in result.stderr
    assert "DJANGO_CACHE_BACKEND" in result.stderr
    assert "PRIVACY_NOTICE_VERSION" in result.stderr  # TEMPORARY draft notice


def test_production_refuses_demo_mode_and_the_public_dev_defaults():
    result = run_manage_check(
        DJANGO_ENV="production",
        TOLET_DEMO="1",
        DJANGO_SECRET_KEY="dev-only-django-secret-key-not-a-secret-never-on-a-server",
        POSTGRES_PASSWORD="dev-only-db-password-not-a-secret",
    )

    assert result.returncode != 0
    assert "Unsafe production settings" in result.stderr
    assert "TOLET_DEMO must be off in production" in result.stderr
    assert "DJANGO_SECRET_KEY is a public dev-only value" in result.stderr
    assert "POSTGRES_PASSWORD is a public dev-only value" in result.stderr


def test_a_demo_server_needs_demo_mode_and_its_key():
    result = run_manage_check(DJANGO_ENV="demo", TOLET_DEMO="0", DEMO_KEY="")

    assert result.returncode != 0
    assert "Unsafe demo settings" in result.stderr
    assert "TOLET_DEMO must be 1 on a demo server" in result.stderr
    assert "DEMO_KEY must be at least 16" in result.stderr
    assert "PRIVACY_NOTICE_VERSION" not in result.stderr  # the draft is fine on a demo


def test_bad_whatsapp_templates_stop_the_start_in_every_environment():
    result = run_manage_check(DJANGO_ENV="dev", WHATSAPP_TEMPLATES='{"owner.weekly": "x"}')

    assert result.returncode != 0
    assert "WHATSAPP_TEMPLATES['owner.weekly'] needs" in result.stderr


def test_unknown_environment_name_is_refused():
    result = run_manage_check(DJANGO_ENV="staging-typo")

    assert result.returncode != 0
    assert "DJANGO_ENV must be dev, test, demo or production" in result.stderr
