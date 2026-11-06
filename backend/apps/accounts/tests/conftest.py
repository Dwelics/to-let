import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.otp import MemoryOtpSender


@pytest.fixture(autouse=True)
def _login_test_setup(settings):
    """Codes go to an in-memory outbox, and rate-limit counters start empty in every test."""
    settings.OTP_SENDER_BACKEND = "apps.accounts.otp.MemoryOtpSender"
    MemoryOtpSender.outbox.clear()
    cache.clear()
    yield
    MemoryOtpSender.outbox.clear()
    cache.clear()


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def no_cooldown(settings):
    """Allow a second code at once (the 60-second wait has its own test)."""
    settings.OTP_RESEND_COOLDOWN_SECONDS = 0
