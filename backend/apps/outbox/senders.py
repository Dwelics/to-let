"""Sending one outbox message, behind one small interface (plan §13.1 rule 3; like
apps/accounts/otp.py).

- Dev: ConsoleSender writes the message to the log (the number masked). ₹0 (D-15).
- Tests: MemorySender keeps what was sent in `MemorySender.sent`.
- Production (D-59): WhatsAppCloudSender sends the approved WhatsApp templates (Meta's Cloud
  API), switched on by its keys. Production settings refuse both senders above.

Choose the sender with the OUTBOX_SENDER_BACKEND setting (a dotted path to the class).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import ClassVar, Protocol

from django.conf import settings
from django.utils.module_loading import import_string

from apps.core import whatsapp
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


class WhatsAppCloudSender:
    """Our outbox messages as approved WhatsApp templates (D-59). WHATSAPP_TEMPLATES maps each
    template key of apps/outbox/messages.py to Meta's template: its name, its language code
    (or one per language: {"en": "en", "kn": "kn"}) and, optionally, the order of its
    placeholders ("params"; else the order apps/outbox/messages.py gives). The quick-reply
    buttons carry our payloads, which the webhook reads back."""

    def send(self, *, channel: str, phone: str, template: str, params: dict) -> str:
        from apps.outbox import messages  # it imports the copy deck's words

        if channel != "whatsapp":
            raise SendError("channel_unsupported", final=True)
        spec = settings.WHATSAPP_TEMPLATES.get(template)
        if spec is None:
            raise SendError("no_template", final=True)
        languages = spec["language"]
        lang = params.get("lang", "en")
        language = (
            languages
            if isinstance(languages, str)
            else languages.get(lang) or next(iter(languages.values()))
        )
        kind = messages.kind_of(template)
        names = spec.get("params") or (list(kind.params) if kind else [])
        components = []
        if names:
            parameters = [{"type": "text", "text": str(params.get(n, ""))} for n in names]
            components.append({"type": "body", "parameters": parameters})
        for index, button in enumerate(kind.buttons if kind else ()):
            components.append(
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": str(index),
                    "parameters": [{"type": "payload", "payload": button.payload}],
                }
            )
        try:
            return whatsapp.send_template(phone, spec["name"], language, components)
        except whatsapp.WhatsAppError as exc:
            raise SendError(exc.code, final=exc.final) from exc


def get_sender() -> Sender:
    return import_string(settings.OUTBOX_SENDER_BACKEND)()
