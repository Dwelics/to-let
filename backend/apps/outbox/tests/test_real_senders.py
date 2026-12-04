"""The real senders (D-59), against a fake HTTP layer: never the network."""

from __future__ import annotations

import pytest

from apps.accounts.otp import Msg91OtpSender, OtpDeliveryError, WhatsAppOtpSender
from apps.core import http
from apps.outbox.senders import SendError, WhatsAppCloudSender

PHONE = "+919876543210"


class FakeProvider:
    """Stands in for http.post_json: records each call, answers with `answer` or raises."""

    def __init__(self, answer=None, error: http.HttpError | None = None):
        self.answer = answer if answer is not None else {}
        self.error = error
        self.calls: list[dict] = []

    def __call__(self, url, *, body, headers=None, timeout=10):
        self.calls.append({"url": url, "body": body, "headers": headers or {}})
        if self.error is not None:
            raise self.error
        return self.answer


@pytest.fixture
def provider(monkeypatch):
    fake = FakeProvider()
    monkeypatch.setattr(http, "post_json", fake)
    return fake


@pytest.fixture
def whatsapp_keys(settings):
    settings.WHATSAPP_PHONE_NUMBER_ID = "1234567890"
    settings.WHATSAPP_ACCESS_TOKEN = "token-for-tests"
    settings.WHATSAPP_GRAPH_VERSION = "v26.0"
    return settings


def test_only_https_addresses_are_called():
    with pytest.raises(ValueError, match="https"):
        http.post_json("http://example.com/", body={})
    with pytest.raises(ValueError, match="https"):
        http.post_json("file:///etc/passwd", body={})


# --- The phone code by SMS (MSG91) -------------------------------------------------------------


def test_msg91_gets_the_template_the_number_and_the_code(settings, provider):
    settings.MSG91_AUTH_KEY = "msg91-key"
    settings.MSG91_OTP_TEMPLATE_ID = "tpl-en"
    settings.MSG91_OTP_TEMPLATE_ID_KN = "tpl-kn"
    provider.answer = {"type": "success", "request_id": "r1"}

    Msg91OtpSender().send(phone=PHONE, code="482913", language="en")
    Msg91OtpSender().send(phone=PHONE, code="482913", language="kn")

    first, second = provider.calls
    assert first["url"].startswith("https://control.msg91.com/api/v5/otp?")
    assert "template_id=tpl-en" in first["url"]
    assert "mobile=919876543210" in first["url"]
    assert "otp=482913" in first["url"]
    assert first["headers"] == {"authkey": "msg91-key"}
    assert "template_id=tpl-kn" in second["url"]


def test_msg91_uses_the_english_template_when_there_is_no_kannada_one(settings, provider):
    settings.MSG91_AUTH_KEY, settings.MSG91_OTP_TEMPLATE_ID = "k", "tpl-en"
    settings.MSG91_OTP_TEMPLATE_ID_KN = ""
    provider.answer = {"type": "success"}

    Msg91OtpSender().send(phone=PHONE, code="111222", language="kn")

    assert "template_id=tpl-en" in provider.calls[0]["url"]


@pytest.mark.parametrize(
    ("answer", "error"),
    [({"type": "error", "message": "no balance"}, None), (None, http.HttpError(503, {}))],
)
def test_a_refused_or_failed_sms_is_a_delivery_error(settings, provider, answer, error):
    settings.MSG91_AUTH_KEY, settings.MSG91_OTP_TEMPLATE_ID = "k", "tpl"
    provider.answer, provider.error = answer or {}, error

    with pytest.raises(OtpDeliveryError):
        Msg91OtpSender().send(phone=PHONE, code="111222", language="en")


# --- The phone code on WhatsApp -----------------------------------------------------------------


def test_the_whatsapp_code_fills_the_body_and_the_copy_button(whatsapp_keys, provider):
    whatsapp_keys.WHATSAPP_OTP_TEMPLATE = "tolet_code"
    whatsapp_keys.WHATSAPP_OTP_LANGUAGES = ["en", "kn"]
    provider.answer = {"messages": [{"id": "wamid.1"}]}

    WhatsAppOtpSender().send(phone=PHONE, code="482913", language="kn")

    call = provider.calls[0]
    assert call["url"] == "https://graph.facebook.com/v26.0/1234567890/messages"
    assert call["headers"] == {"Authorization": "Bearer token-for-tests"}
    template = call["body"]["template"]
    assert call["body"]["to"] == "919876543210"
    assert template["name"] == "tolet_code"
    assert template["language"] == {"code": "kn"}
    assert [c["parameters"][0]["text"] for c in template["components"]] == ["482913", "482913"]


def test_the_whatsapp_code_falls_back_to_the_first_language(whatsapp_keys, provider):
    whatsapp_keys.WHATSAPP_OTP_TEMPLATE = "tolet_code"
    whatsapp_keys.WHATSAPP_OTP_LANGUAGES = ["en"]
    provider.answer = {"messages": [{"id": "wamid.2"}]}

    WhatsAppOtpSender().send(phone=PHONE, code="482913", language="kn")

    assert provider.calls[0]["body"]["template"]["language"] == {"code": "en"}


# --- Outbox messages on WhatsApp ------------------------------------------------------------------


def test_an_owner_check_goes_with_its_params_and_answer_buttons(whatsapp_keys, provider):
    whatsapp_keys.WHATSAPP_TEMPLATES = {
        "owner_check": {"name": "owner_weekly_check", "language": {"en": "en", "kn": "kn"}}
    }
    provider.answer = {"messages": [{"id": "wamid.HBg"}]}
    params = {"name": "Lakshmi", "bhk": "2 BHK", "area": "Sector 2", "lang": "kn"}

    message_id = WhatsAppCloudSender().send(
        channel="whatsapp", phone=PHONE, template="owner_check", params=params
    )

    assert message_id == "wamid.HBg"
    template = provider.calls[0]["body"]["template"]
    assert template["name"] == "owner_weekly_check"
    assert template["language"] == {"code": "kn"}
    body, *buttons = template["components"]
    assert [p["text"] for p in body["parameters"]] == ["Lakshmi", "2 BHK", "Sector 2"]
    assert [b["parameters"][0]["payload"] for b in buttons] == ["still_free", "rented", "call_me"]


def test_a_template_may_set_its_own_placeholder_order(whatsapp_keys, provider):
    whatsapp_keys.WHATSAPP_TEMPLATES = {
        "owner_check": {"name": "x", "language": "en", "params": ["area", "name"]}
    }
    provider.answer = {"messages": [{"id": "wamid.3"}]}

    WhatsAppCloudSender().send(
        channel="whatsapp",
        phone=PHONE,
        template="owner_check",
        params={"name": "Ravi", "bhk": "1 BHK", "area": "Sector 7"},
    )

    body = provider.calls[0]["body"]["template"]["components"][0]
    assert [p["text"] for p in body["parameters"]] == ["Sector 7", "Ravi"]


def test_a_message_without_an_approved_template_or_by_sms_is_refused_for_good(
    whatsapp_keys, provider
):
    whatsapp_keys.WHATSAPP_TEMPLATES = {}
    sender = WhatsAppCloudSender()

    with pytest.raises(SendError) as no_template:
        sender.send(channel="whatsapp", phone=PHONE, template="owner_check", params={})
    with pytest.raises(SendError) as by_sms:
        sender.send(channel="sms", phone=PHONE, template="owner_check", params={})

    assert (no_template.value.code, no_template.value.final) == ("no_template", True)
    assert by_sms.value.final
    assert provider.calls == []


@pytest.mark.parametrize(
    ("error", "code", "final"),
    [
        (http.HttpError(400, {"error": {"code": 131026}}), "refused_131026", True),
        (http.HttpError(400, {"error": {"code": 132001}}), "refused_132001", True),
        (http.HttpError(429, {}), "rate_limited", False),
        (http.HttpError(400, {"error": {"code": 130429}}), "rate_limited", False),
        (http.HttpError(401, {"error": {"code": 190}}), "not_allowed", False),
        (http.HttpError(502, {}), "provider_down", False),
        (http.HttpError(0, {"error": "TimeoutError"}), "network", False),
    ],
)
def test_metas_errors_are_sorted_into_retry_later_or_final(
    whatsapp_keys, provider, error, code, final
):
    whatsapp_keys.WHATSAPP_TEMPLATES = {"owner_thanks": {"name": "thanks", "language": "en"}}
    provider.error = error

    with pytest.raises(SendError) as refused:
        WhatsAppCloudSender().send(
            channel="whatsapp", phone=PHONE, template="owner_thanks", params={}
        )

    assert (refused.value.code, refused.value.final) == (code, final)
