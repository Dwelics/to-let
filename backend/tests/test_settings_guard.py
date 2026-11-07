"""End to end: Django itself refuses to start with unsafe production settings.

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
        DJANGO_ENV="production", DJANGO_DEBUG="true", S3_ENDPOINT_URL="http://storage:9000"
    )

    assert result.returncode != 0
    assert "Unsafe production settings" in result.stderr
    assert "DJANGO_DEBUG" in result.stderr
    assert "S3_ENDPOINT_URL" in result.stderr
    assert "S3_PUBLIC_ENDPOINT_URL" in result.stderr  # dev default = http://localhost:9000
    assert "S3_CORS_ALLOWED_ORIGINS" in result.stderr  # dev default = http://localhost:8000
    assert "DJANGO_MAILER_BACKEND" in result.stderr  # dev default = console mailer
    assert "OTP_SENDER_BACKEND" in result.stderr  # dev default = console OTP sender
    assert "OUTBOX_SENDER_BACKEND" in result.stderr  # dev default = console message sender
    assert "DJANGO_CACHE_BACKEND" in result.stderr  # dev default = local-memory cache
    assert "PRIVACY_NOTICE_VERSION" in result.stderr  # TEMPORARY draft notice


def test_unknown_environment_name_is_refused():
    result = run_manage_check(DJANGO_ENV="staging-typo")

    assert result.returncode != 0
    assert "DJANGO_ENV must be dev, test or production" in result.stderr
