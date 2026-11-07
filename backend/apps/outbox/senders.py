"""Sending one outbox message, behind one small interface (plan §13.1 rule 3; like
apps/accounts/otp.py).

- Dev: ConsoleSender writes the message to the log (the number masked). ₹0 (D-15).
- Tests: MemorySender keeps what was sent in `MemorySender.sent`.
- Production: a real WhatsApp/SMS sender is written when the provider is chosen at deploy time
  (P4-I06, P4-L03). Production settings refuse both senders above (config/safety.py).

Choose the sender with the OUTBOX_SENDER_BACKEND setting (a dotted path to the class).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import ClassVar, Protocol

from django.conf import settings
from django.utils.module_loading import import_string

from apps.core.phone import mask_phone

logger = logging.getLogger(__name__)


class SendError(Exception):
    """The provider refused or failed. `code` is stored on the message (never a text)."""

    def __init__(self, code: str, *, final: bool = False):
        super().__init__(code)
        self.code = code
        self.final = final  # True: retrying can't help (e.g. not a WhatsApp number)


class Sender(Protocol):
    def send(self, *, channel: str, phone: str, template: str, params: dict) -> str:
        """Deliver one message to `phone` (+91XXXXXXXXXX). Return the provider's message id.
        Raise SendError when it can't be delivered."""


@dataclass(frozen=True)
class SentMessage:
    channel: str
    phone: str
    template: str
    params: dict


class ConsoleSender:
    """DEV ONLY: writes the message to the log instead of sending it."""

    def send(self, *, channel: str, phone: str, template: str, params: dict) -> str:
        logger.warning(
            "DEV ONLY - %s message %s to %s (console sender; refused in production)",
            channel,
            template,
            mask_phone(phone),
        )
        return "console"


class MemorySender:
    """TESTS ONLY: keeps every sent message in `sent`; set `fail_with` to make it fail."""

    sent: ClassVar[list[SentMessage]] = []
    fail_with: ClassVar[SendError | None] = None

    def send(self, *, channel: str, phone: str, template: str, params: dict) -> str:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append(SentMessage(channel, phone, template, dict(params)))
        return f"memory-{len(self.sent)}"


def get_sender() -> Sender:
    return import_string(settings.OUTBOX_SENDER_BACKEND)()
