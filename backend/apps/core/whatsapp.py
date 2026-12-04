"""Sending one approved WhatsApp template through Meta's WhatsApp Cloud API (D-59): the phone
code (apps/accounts/otp.py) and the outbox's messages (apps/outbox/senders.py) both use it.

Needs WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_ACCESS_TOKEN (a system user's permanent token).
Meta's errors are sorted into "try again later" and "final" (retrying can't help).
"""

from __future__ import annotations

from django.conf import settings

from apps.core import http

# Meta's error codes (developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes).
RATE_LIMITED = {4, 80007, 130429, 131048, 131056}
FINAL = {
    100,  # a wrong parameter
    131026,  # the number can't get WhatsApp messages
    131047,  # more than 24 hours since the person wrote: a template is needed
    131051,  # an unsupported message type
    132000,  # the template's parameters don't match
    132001,  # no such template (or not in this language)
    132005,  # the filled-in text is too long
    132007,  # the template breaks a WhatsApp policy
    132012,  # a parameter has the wrong format
}
NOT_ALLOWED = {10, 190, 200}  # the token or its permissions: fix the settings, then it works


class WhatsAppError(Exception):
    def __init__(self, code: str, *, final: bool):
        super().__init__(code)
        self.code = code
        self.final = final


def _error(exc: http.HttpError) -> WhatsAppError:
    meta = (exc.answer.get("error") or {}) if isinstance(exc.answer.get("error"), dict) else {}
    code = meta.get("code")
    if exc.status == 0:
        return WhatsAppError("network", final=False)
    if exc.status == 429 or code in RATE_LIMITED:
        return WhatsAppError("rate_limited", final=False)
    if code in FINAL:
        return WhatsAppError(f"refused_{code}", final=True)
    if code in NOT_ALLOWED or exc.status in (401, 403):
        return WhatsAppError("not_allowed", final=False)
    if exc.status >= 500:
        return WhatsAppError("provider_down", final=False)
    return WhatsAppError(f"refused_{code or exc.status}", final=False)


def send_template(phone: str, name: str, language: str, components: list[dict]) -> str:
    """Send the approved template `name` in `language` to `phone` (+91XXXXXXXXXX); return
    Meta's message id ("wamid...")."""
    url = (
        f"https://graph.facebook.com/{settings.WHATSAPP_GRAPH_VERSION}/"
        f"{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    )
    body = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": phone.removeprefix("+"),
        "type": "template",
        "template": {"name": name, "language": {"code": language}, "components": components},
    }
    try:
        answer = http.post_json(
            url, body=body, headers={"Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}"}
        )
    except http.HttpError as exc:
        raise _error(exc) from exc
    try:
        return str(answer["messages"][0]["id"])
    except (KeyError, IndexError, TypeError) as exc:
        raise WhatsAppError("no_message_id", final=False) from exc
