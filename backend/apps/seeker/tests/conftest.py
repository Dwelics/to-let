import pytest
from django.core.cache import cache

from apps.accounts.otp import MemoryOtpSender


@pytest.fixture(autouse=True)
def _codes_and_counters(settings):
    """Login codes go to an in-memory outbox (the browser test reads them there too), and rate
    limits and reused photo links start empty in every test. TEST SETUP ONLY."""
    settings.OTP_SENDER_BACKEND = "apps.accounts.otp.MemoryOtpSender"
    MemoryOtpSender.outbox.clear()
    cache.clear()
    yield
    MemoryOtpSender.outbox.clear()
    cache.clear()
