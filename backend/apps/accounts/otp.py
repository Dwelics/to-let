"""Sending login codes to phones, behind one small interface (plan §13.1 rule 3).

- Dev: ConsoleOtpSender writes the code to the log (`docker compose logs web`). ₹0 (D-15).
- Tests: MemoryOtpSender keeps the codes in `MemoryOtpSender.outbox`.
- Production: a real sender (a DLT-registered SMS provider or a WhatsApp authentication
  template) is written when the provider is chosen at deploy time. Production settings
  refuse both senders above (config/safety.py).

Choose the sender with the OTP_SENDER_BACKEND setting (a dotted path to the class).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import ClassVar, Protocol

from django.conf import settings
from django.utils.module_loading import import_string

from apps.core.phone import mask_phone

logger = logging.getLogger(__name__)


class OtpDeliveryError(Exception):
    """The code could not be delivered (provider down, number unreachable, ...)."""


class OtpSender(Protocol):
    def send(self, *, phone: str, code: str, language: str) -> None:
        """Deliver `code` to `phone` (+91XXXXXXXXXX) in `language` ("en" or "kn").

        Raise OtpDeliveryError when the provider refuses or fails, so the code is not counted.
        """


@dataclass(frozen=True)
class SentCode:
    phone: str
    code: str
    language: str


class ConsoleOtpSender:
    """DEV ONLY: writes the code to the log instead of sending an SMS."""

    def send(self, *, phone: str, code: str, language: str) -> None:
        logger.warning(
            "DEV ONLY - login code for %s: %s (console sender; refused in production)",
            mask_phone(phone),
            code,
        )


class MemoryOtpSender:
    """TESTS ONLY: keeps every sent code in `outbox` (like Django's locmem email backend)."""

    outbox: ClassVar[list[SentCode]] = []

    def send(self, *, phone: str, code: str, language: str) -> None:
        self.outbox.append(SentCode(phone=phone, code=code, language=language))


def get_sender() -> OtpSender:
    return import_string(settings.OTP_SENDER_BACKEND)()
