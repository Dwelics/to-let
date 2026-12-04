"""The owner's phone, in demo mode (ADR-0011): what To-Let sends an owner on WhatsApp, and the
owner's answers, without WhatsApp. Demo mode only (404 otherwise); on a public demo server
(DEMO_KEY set) the demo key first, like the one-tap sign-in.

    /demo/phone/              the chats: one per owner who has messages from us, newest first
    /demo/phone/?home=<id>    the chat of that home's owner
    POST /demo/phone/answer/  a tapped button or typed words, handled by the very code that
                              handles a real WhatsApp message (apps/outbox/webhook.handle)

A message still waiting in our outbox (the worker sends every minute, never 9 pm - 8 am) shows
here as delivered: the demo phone stands for WhatsApp itself. Answering one marks it sent, with
an id of its own, so the answer finds it the way a real reply does. The owner's own words stay
only in this browser's session: the real webhook keeps no words either. No phone number is shown.
"""

from __future__ import annotations

import secrets
from datetime import datetime

from django.db.models import Max
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from apps.core.icons import svg
from apps.core.words import t
from apps.demo.views import _demo_only, _key_needed
from apps.listings.models import Lister, Listing
from apps.outbox import messages, webhook
from apps.outbox.models import Channel, MessageStatus, OutboxMessage
from apps.posting.models import Post
from apps.seeker.contact import seeker_of
from apps.seeker.views import _finish, choose_language, common_words

CHATS = 20
THREAD = 40
SAID_KEPT = 30  # the owner's own words kept per chat, in the session
SESSION_KEY = "demo_phone_said"
SHOWN = (MessageStatus.PENDING, MessageStatus.SENT)
# What happened after an answer (the webhook's outcome) -> a demo note under the chat.
NOTES = {
    "shown": "shown",
    "to_person": "to_person",
    "waiting_media": "waiting_media",
    "submitted": "to_person",
    "in_review": "to_person",
    "published": "shown",
    "closed": "closed",
    "confirmed": "confirmed",
    "rented": "rented",
    "call_me": "call_me",
    "already": "already",
    "wrong_number": "wrong",
    "unknown_code": "wrong",
    "stopped": "stopped",
    "stop_nothing": "stopped",
}


def _guard(request: HttpRequest) -> HttpResponse | None:
    _demo_only()
    if _key_needed(request):
        return redirect("demo-try")
    return None


def _owner_of(public_id: str) -> tuple[Listing, Lister]:
    listing = (
        Listing.objects.select_related("lister", "home__locality")
        .filter(public_id=public_id)
        .first()
    )
    if listing is None or listing.lister is None:
        raise Http404
    return listing, listing.lister


def _ours(lister_id: int):
    return OutboxMessage.objects.filter(
        lister_id=lister_id, channel=Channel.WHATSAPP, status__in=SHOWN
    ).select_related("listing")


def _text(message: OutboxMessage) -> tuple[str, str, list[dict]]:
    """(body, footer, buttons) of one of our messages, in the owner's language."""
    kind = messages.kind_of(message.template)
    if kind is None:
        return "", "", []
    params = dict(message.params or {})
    lang = params.pop("lang", "") or "en"
    body = t(kind.words, lang, **{name: params.get(name, "") for name in kind.params})
    footer = t(kind.footer, lang) if kind.footer else ""
    buttons = [{"payload": b.payload, "words": t(b.words, lang)} for b in kind.buttons]
    return body, footer, buttons


def _said(request: HttpRequest, lister: Lister) -> list[dict]:
    return list(request.session.get(SESSION_KEY, {}).get(str(lister.pk), []))


def _remember(request: HttpRequest, lister: Lister, words: str, note: str, at: datetime) -> None:
    kept = dict(request.session.get(SESSION_KEY, {}))
    rows = list(kept.get(str(lister.pk), []))
    rows.append({"words": words[:200], "at": at.isoformat(), "note": note})
    kept[str(lister.pk)] = rows[-SAID_KEPT:]
    request.session[SESSION_KEY] = kept


def _clock(moment) -> str:
    return timezone.localtime(moment).strftime("%H:%M")


def _name(lister: Lister, listing: Listing | None, lang: str) -> str:
    if lister.display_name:
        return lister.display_name
    if listing is not None:
        return t(
            "demo.phone.owner_of",
            lang,
            bhk=t(f"choice.bhk.{listing.home.bhk}", lang),
            area=listing.home.locality.name,
        )
    return t("demo.phone.owner", lang)


def _icons() -> dict:
    names = ("arrow_back", "send", "check", "info", "chat", "smartphone", "home", "lock")
    return {name: svg(name) for name in names}


@require_safe
def phone(request: HttpRequest) -> HttpResponse:
    stop = _guard(request)
    if stop is not None:
        return stop
    lang, chosen = choose_language(request)
    words = common_words(request, lang)
    words["icons"] = {**words["icons"], **_icons()}
    words.update(
        title=t("demo.phone.title", lang),
        lead=t("demo.phone.lead", lang),
        note=t("demo.phone.note", lang),
        chats_words=t("demo.phone.chats", lang),
        to_let="To-Let",
    )
    home = request.GET.get("home", "")
    if not home:
        words.update(chats=_chats(lang), none=t("demo.phone.none", lang))
        response = render(request, "demo/phone.html", words)
        return _finish(request, response, lang, chosen, forms=True, private=True)
    listing, lister = _owner_of(home)
    thread = []
    for message in _ours(lister.pk).order_by("-created_at", "-pk")[:THREAD]:
        body, footer, buttons = _text(message)
        if body:
            thread.append(
                {
                    "ours": True,
                    "id": message.pk,
                    "body": body,
                    "footer": footer,
                    "buttons": buttons,
                    "at": message.sent_at or message.created_at,
                }
            )
    for row in _said(request, lister):
        at = datetime.fromisoformat(row["at"])
        thread.append({"ours": False, "body": row["words"], "at": at, "note": row["note"]})
    thread.sort(key=lambda row: row["at"])
    for row in thread:
        row["time"] = _clock(row["at"])
        if not row["ours"] and row.get("note"):
            row["note_words"] = t(f"demo.phone.said.{row['note']}", lang)
    post = Post.objects.filter(listing=listing).first()
    user = seeker_of(request)
    words.update(
        home=listing.public_id,
        chat_name=_name(lister, listing, lang),
        thread=thread,
        typed=f"YES {post.code}" if post is not None and post.waiting_for_owner else "",
        type_words=t("demo.phone.type", lang),
        send_words=t("demo.phone.send", lang),
        back_words=t("demo.phone.chats", lang),
        post_href=(
            f"/post/{listing.public_id}/"
            if post is not None and user is not None and post.poster_id == user.pk
            else ""
        ),
        post_words=t("demo.phone.to_post", lang),
    )
    response = render(request, "demo/phone.html", words)
    return _finish(request, response, lang, chosen, forms=True, private=True)


def _chats(lang: str) -> list[dict]:
    newest = (
        OutboxMessage.objects.filter(
            channel=Channel.WHATSAPP, lister__isnull=False, status__in=SHOWN
        )
        .values("lister")
        .annotate(last=Max("created_at"))
        .order_by("-last")[:CHATS]
    )
    rows = []
    for item in newest:
        last = (
            _ours(item["lister"])
            .filter(listing__isnull=False)
            .select_related("lister", "listing__home__locality")
            .order_by("-created_at", "-pk")
            .first()
        )
        if last is None:
            continue
        body, _footer, _buttons = _text(last)
        rows.append(
            {
                "href": f"/demo/phone/?home={last.listing.public_id}",
                "name": _name(last.lister, last.listing, lang),
                "last": body[:90] + ("…" if len(body) > 90 else ""),
                "time": _clock(item["last"]),
            }
        )
    return rows


def _delivered(message: OutboxMessage) -> None:
    """The demo phone stands for WhatsApp: a message waiting in our outbox counts as delivered
    the moment the owner answers it, with an id of its own (the console sender's ids are not)."""
    if message.status == MessageStatus.SENT and message.provider_message_id.startswith("demo-"):
        return
    message.status = MessageStatus.SENT
    # Delivered when we queued it: before the owner's answer, as in the chat (never "now").
    message.sent_at = message.sent_at or message.created_at
    message.provider_message_id = f"demo-{message.pk}"
    message.save(update_fields=["status", "sent_at", "provider_message_id"])


def tap(message: OutboxMessage, payload: str) -> str:
    """The owner taps a button of our message: what the real webhook does with it. Raises
    LookupError for a button the message doesn't have."""
    _body, _footer, buttons = _text(message)
    button = next((b for b in buttons if b["payload"] == payload), None)
    if button is None or message.lister is None:
        raise LookupError(payload)
    _delivered(message)
    return webhook.handle(
        _inbound(
            message.lister,
            type="button",
            button={"payload": payload, "text": button["words"]},
            context={"id": message.provider_message_id},
        )
    )


def _inbound(lister: Lister, **fields) -> dict:
    """A message from the owner's own number, as Meta delivers it."""
    return {
        "id": f"demo-in-{secrets.token_hex(8)}",
        "from": lister.phone.lstrip("+"),
        "timestamp": str(int(timezone.now().timestamp())),
        **fields,
    }


@require_POST
def answer(request: HttpRequest) -> HttpResponse:
    stop = _guard(request)
    if stop is not None:
        return stop
    listing, lister = _owner_of(request.POST.get("home", ""))
    said_at = timezone.now()  # before our reply, which the answer may queue: the chat's order
    payload = request.POST.get("payload", "")
    typed = " ".join(request.POST.get("text", "").split())[:200]
    if payload:
        ours = _ours(lister.pk).filter(pk=request.POST.get("message") or 0).first()
        if ours is None:
            raise Http404
        try:
            outcome = tap(ours, payload)
        except LookupError:
            raise Http404 from None
        said = next(b["words"] for b in _text(ours)[2] if b["payload"] == payload)
    elif typed:
        outcome = webhook.handle(_inbound(lister, type="text", text={"body": typed}))
        said = typed
    else:
        return redirect(f"/demo/phone/?home={listing.public_id}")
    _remember(request, lister, said, NOTES.get(outcome, "other"), said_at)
    return redirect(f"/demo/phone/?home={listing.public_id}#end")
