"""What people send us on WhatsApp, from Meta's Cloud API webhook (P4-I06, D-59).

- GET: Meta's one-time check (hub.verify_token must equal WHATSAPP_VERIFY_TOKEN).
- POST: checked by its X-Hub-Signature-256 (HMAC-SHA256 of the raw body with
  WHATSAPP_APP_SECRET, compared in constant time); anything unsigned is refused (403). Each
  message is handled once (InboundMessage keeps its id; Meta may deliver it again). A button
  tapped on our weekly "still free?" goes to apps/listings/owner_check.answer; a button on
  "someone shared your home", or "YES <code>" written from the owner's own number, goes to
  apps/posting/service.py (ADR-0011 D-62); "STOP" withdraws the person's yes to these
  messages. Meta always gets 200 back for a signed request, even when a message can't be
  used, so it doesn't keep sending it.
With either setting empty the address doesn't exist (404). No phone number or words are kept.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime

from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseForbidden
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.accounts.models import User
from apps.listings import owner_check
from apps.listings.models import Lister, PublicationState
from apps.outbox import messages
from apps.outbox.models import Channel, InboundMessage, OutboxMessage
from apps.outbox.service import enqueue
from apps.posting import service as posting
from apps.posting.models import Post
from apps.privacy.models import ConsentPurpose, ConsentRecord

logger = logging.getLogger(__name__)

REPLY_FOR = {
    "confirmed": messages.OWNER_THANKS,
    "rented": messages.OWNER_RENTED,
    "call_me": messages.OWNER_CALL_ME,
}


def _signed(request: HttpRequest) -> bool:
    expected = (
        "sha256="
        + hmac.new(settings.WHATSAPP_APP_SECRET.encode(), request.body, hashlib.sha256).hexdigest()
    )
    return hmac.compare_digest(request.headers.get("X-Hub-Signature-256", ""), expected)


@csrf_exempt  # Meta can't hold our CSRF token: the signature protects this address instead
@require_http_methods(["GET", "POST"])
def whatsapp_webhook(request: HttpRequest) -> HttpResponse:
    if not settings.WHATSAPP_APP_SECRET or not settings.WHATSAPP_VERIFY_TOKEN:
        raise Http404
    if request.method == "GET":
        token = request.GET.get("hub.verify_token", "")
        if request.GET.get("hub.mode") == "subscribe" and hmac.compare_digest(
            token.encode(), settings.WHATSAPP_VERIFY_TOKEN.encode()
        ):
            return HttpResponse(request.GET.get("hub.challenge", ""), content_type="text/plain")
        return HttpResponseForbidden()
    if not _signed(request):
        return HttpResponseForbidden()
    try:
        payload = json.loads(request.body or b"{}")
    except UnicodeDecodeError, json.JSONDecodeError:
        return HttpResponse(status=200)
    for message in _messages(payload):
        try:
            handle(message)
        except Exception:  # one bad message must not stop the others, nor fail Meta's call
            logger.exception("whatsapp: could not handle message %s", message.get("id", "?"))
    return HttpResponse(status=200)


def _messages(payload: dict):
    for entry in payload.get("entry", []) or []:
        for change in entry.get("changes", []) or []:
            for message in (change.get("value") or {}).get("messages", []) or []:
                if isinstance(message, dict):
                    yield message


def _words(message: dict) -> tuple[str, str]:
    """(the button's payload, the words) of one message."""
    kind = message.get("type", "")
    if kind == "button":
        button = message.get("button") or {}
        return str(button.get("payload", "")), str(button.get("text", ""))
    if kind == "interactive":
        reply = (message.get("interactive") or {}).get("button_reply") or {}
        return str(reply.get("id", "")), str(reply.get("title", ""))
    if kind == "text":
        return "", str((message.get("text") or {}).get("body", ""))
    return "", ""


def _when(message: dict) -> datetime:
    try:
        return datetime.fromtimestamp(int(message.get("timestamp", "")), tz=UTC)
    except TypeError, ValueError:
        return timezone.now()


def handle(message: dict) -> str:
    """One message, once. Returns what we did (also kept as InboundMessage.outcome)."""
    message_id = str(message.get("id", ""))[:100]
    if not message_id:
        return "no_id"
    with transaction.atomic():
        inbound, created = InboundMessage.objects.get_or_create(
            provider_message_id=message_id, defaults={"kind": str(message.get("type", ""))[:20]}
        )
        if not created:
            return "repeated"
        answered = (message.get("context") or {}).get("id")
        ours = (
            OutboxMessage.objects.filter(provider_message_id=answered)
            .select_related("listing")
            .first()
            if answered
            else None
        )
        payload, text = _words(message)
        sender = str(message.get("from", ""))
        if text.strip().upper() == "STOP":
            outcome = _stop(ours, sender)
        elif ours and ours.listing_id and ours.template in messages.SHARED_ASKS:
            outcome = _shared_answer(ours, payload, text, message_id, _when(message))
        elif (said := posting.answer_from_whatsapp(sender, text, at=_when(message))) is not None:
            # "YES <code>" from the owner's own number: a home a tenant or neighbour shared
            # (ADR-0011 D-62). Only that number counts; anything else is "wrong_number".
            outcome = said
            asked = _question_for(text)
            _thank(asked, said, message_id)  # as for a tap on "Yes, show it"
            ours = ours or asked
        else:
            code = messages.answer_for(payload, text)
            if code and ours and ours.listing_id and ours.template in messages.OWNER_ASKS:
                outcome = owner_check.answer(ours.listing, code, at=_when(message))
                _reply(ours, REPLY_FOR.get(outcome), message_id)
            else:
                outcome = "ignored"
        inbound.reply_to = ours
        inbound.outcome = outcome[:30]
        inbound.save(update_fields=["reply_to", "outcome"])
    return outcome


def _shared_answer(ours: OutboxMessage, payload: str, text: str, message_id: str, at) -> str:
    """A button tapped on "someone shared your home" (ADR-0011 D-62): the owner's answer."""
    answer = messages.shared_answer_for(payload, text)
    post = Post.objects.filter(listing_id=ours.listing_id).first()
    if answer is None or post is None:
        return "ignored"
    outcome = posting.answer_from_button(post, answer, at=at)
    if answer == messages.SHOW_IT:
        _thank(ours, outcome, message_id)
    return outcome


# Our reply to the owner's yes about a shared home: true to where the home is now. It says
# "on To-Let now" only when it is; otherwise a check comes first (a person, or the video).
NO_THANKS = ("already", "unknown_code", "wrong_number", "ignored")
SHOWN = ("shown", PublicationState.PUBLISHED)


def _thank(asked: OutboxMessage | None, outcome: str, message_id: str) -> None:
    if asked is None or outcome in NO_THANKS:
        return
    shown = outcome in SHOWN
    _reply(
        asked,
        messages.OWNER_SHARED_THANKS if shown else messages.OWNER_SHARED_CHECKING,
        message_id,
    )


def _question_for(text: str) -> OutboxMessage | None:
    """Our question that a "YES <code>" answers (the newest, if we asked twice)."""
    code = posting.code_in(text)
    post = Post.objects.filter(code=code).first() if code else None
    if post is None:
        return None
    return (
        OutboxMessage.objects.filter(listing_id=post.listing_id, template__in=messages.SHARED_ASKS)
        .order_by("-pk")
        .first()
    )


def _reply(ours: OutboxMessage, template: str | None, message_id: str) -> None:
    if template is None or ours.lister_id is None:
        return
    enqueue(
        key=f"reply:{message_id}",
        channel=Channel.WHATSAPP,
        template=template,
        lister=ours.lister,
        params={"lang": ours.params.get("lang", "en")},
        listing=ours.listing,
    )


def _stop(ours: OutboxMessage | None, sender: str) -> str:
    """Withdraw the yes to our messages of whoever wrote STOP (the owner's weekly check, or a
    seeker's alerts)."""
    now = timezone.now()
    listers, users = set(), set()
    if ours is not None:
        listers.add(ours.lister_id) if ours.lister_id else users.add(ours.user_id)
    if sender:
        phone_hash = Lister.hash_for("+" + sender.lstrip("+"))
        listers.update(Lister.objects.filter(phone_hash=phone_hash).values_list("pk", flat=True))
        users.update(User.objects.filter(phone_hash=phone_hash).values_list("pk", flat=True))
    withdrawn = (
        ConsentRecord.objects.active()
        .filter(
            purpose__in=(ConsentPurpose.OWNER_UPDATES, ConsentPurpose.SEEKER_ALERTS),
        )
        .filter(lister_id__in=listers or [None])
        .update(withdrawn_at=now)
    )
    withdrawn += (
        ConsentRecord.objects.active()
        .filter(purpose=ConsentPurpose.SEEKER_ALERTS, user_id__in=users or [None])
        .update(withdrawn_at=now)
    )
    return "stopped" if withdrawn else "stop_nothing"
