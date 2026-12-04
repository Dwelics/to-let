"""The demo's phone-code sender (ADR-0010 D-55): nothing is sent. Like the console sender it
writes the code to the log, and it keeps the last code for each phone for a few minutes so the
code page can show it ("Demo: your code is 123456"). Demo mode only: production refuses it
(config/safety.py), and the code page shows a code only while demo mode is on.
"""

from __future__ import annotations

import hashlib

from django.conf import settings
from django.core.cache import cache

from apps.accounts.otp import ConsoleOtpSender

KEEP_SECONDS = 300  # as long as a code is valid (OTP_CODE_TTL_SECONDS)
SENDER = "apps.demo.otp.DemoOtpSender"


def _key(phone: str) -> str:
    # Never the number itself in the cache's key.
    return "demo-otp:" + hashlib.sha256(phone.encode()).hexdigest()[:40]


class DemoOtpSender:
    """DEMO ONLY: logs the code (like the console sender) and keeps it for the code page."""

    def send(self, *, phone: str, code: str, language: str) -> None:
        ConsoleOtpSender().send(phone=phone, code=code, language=language)
        cache.set(_key(phone), code, KEEP_SECONDS)


def waiting_code(phone: str) -> str | None:
    """The code just sent to this phone, if demo mode shows codes on screen; else None."""
    if not settings.DEMO_MODE or settings.OTP_SENDER_BACKEND != SENDER:
        return None
    return cache.get(_key(phone))
