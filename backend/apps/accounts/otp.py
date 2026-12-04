"""Sending login codes to phones, behind one small interface (plan §13.1 rule 3).

- Dev: ConsoleOtpSender writes the code to the log (`docker compose logs web`). ₹0 (D-15).
- Tests: MemoryOtpSender keeps the codes in `MemoryOtpSender.outbox`.
- Production (D-59): Msg91OtpSender (an SMS through MSG91, with a DLT-registered template) or
  WhatsAppOtpSender (Meta's authentication template), switched on by their keys. Production
  settings refuse the senders above (config/safety.py).

Choose the sender with the OTP_SENDER_BACKEND setting (a dotted path to the class).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import ClassVar, Protocol
from urllib.parse import urlencode

from django.conf import settings
from django.utils.module_loading import import_string

from apps.core import http, whatsapp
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


class Msg91OtpSender:
    """The code by SMS through MSG91's OTP API (D-59). Needs MSG91_AUTH_KEY and the
    DLT-registered OTP template's id (MSG91_OTP_TEMPLATE_ID; MSG91_OTP_TEMPLATE_ID_KN for
    Kannada). The template carries the code (##OTP##) and ends with the WebOTP line
    "@<domain> ###OTP##" so Android phones fill it in."""

    URL = "https://control.msg91.com/api/v5/otp"

    def send(self, *, phone: str, code: str, language: str) -> None:
        template = (language == "kn" and settings.MSG91_OTP_TEMPLATE_ID_KN) or (
            settings.MSG91_OTP_TEMPLATE_ID
        )
        query = urlencode(
            {
                "template_id": template,
                "mobile": phone.removeprefix("+"),
                "otp": code,
                "otp_expiry": max(1, settings.OTP_CODE_TTL_SECONDS // 60),
            }
        )
        try:
            answer = http.post_json(
                f"{self.URL}?{query}", body={}, headers={"authkey": settings.MSG91_AUTH_KEY}
            )
        except http.HttpError as exc:
            raise OtpDeliveryError(f"msg91: HTTP {exc.status}") from exc
        if answer.get("type") != "success":
            raise OtpDeliveryError("msg91: refused")


class WhatsAppOtpSender:
    """The code on WhatsApp through Meta's approved authentication template (D-59): its body
    and its "copy code" button both carry the code. Needs the WHATSAPP_* keys and
    WHATSAPP_OTP_TEMPLATE; WHATSAPP_OTP_LANGUAGES lists the template's languages."""

    def send(self, *, phone: str, code: str, language: str) -> None:
        languages = settings.WHATSAPP_OTP_LANGUAGES or ["en"]
        chosen = language if language in languages else languages[0]
        components = [
            {"type": "body", "parameters": [{"type": "text", "text": code}]},
            {
                "type": "button",
                "sub_type": "url",
                "index": "0",
                "parameters": [{"type": "text", "text": code}],
            },
        ]
        try:
            whatsapp.send_template(phone, settings.WHATSAPP_OTP_TEMPLATE, chosen, components)
        except whatsapp.WhatsAppError as exc:
            raise OtpDeliveryError(f"whatsapp: {exc.code}") from exc


def get_sender() -> OtpSender:
    return import_string(settings.OTP_SENDER_BACKEND)()
