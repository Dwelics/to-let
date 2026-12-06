"""The phone code -> the owner's number (P4-I04, F2-06…F2-09) and "Tell me when one comes"
(P4-I14, F2-11/F2-12), drawn on the server like every seeker page (ADR-0009 §2.10).

    /homes/<id>/contact/        F2-06 your number (POST: send the code) · signed in: F2-08
    /homes/<id>/contact/code/   F2-07 the code (POST: check it, or send it again) · F2-09
    /tell-me/?<search>          F2-11 "Tell me when one comes": your yes to WhatsApp + work place
    /tell-me/phone/?<search>    F2-06 for the wish · /tell-me/code/?<search>  F2-07 for the wish
    /my-searches/               F2-12 the searches we look for you, each with Stop

Forms post to our own address with Django's CSRF token. Only the code page runs a script: our
own small file that lets Android fill the code from the SMS (WebOTP) and counts down "Send
again". Pages with a phone number on them are never cached. The rules live in contact.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, urlencode

from django.conf import settings
from django.contrib.auth import login
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, QueryDict
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts import otp_login
from apps.accounts.throttles import OtpRequestThrottle, OtpVerifyThrottle
from apps.core.phone import normalize_indian_phone
from apps.core.words import day_month, t
from apps.demo.otp import waiting_code
from apps.listings.models import Listing, Source
from apps.seeker import contact
from apps.seeker.models import ContactChannel, SavedSearch
from apps.seeker.search import Search
from apps.seeker.views import _finish, choose_language, common_words, gone

CODE_DIGITS = otp_login.CODE_DIGITS


class SeeOther(HttpResponseRedirect):
    """303: after a form, the browser asks the next page with GET (the back button is safe)."""

    status_code = 303


@dataclass(frozen=True)
class Flow:
    """One way through the phone code: to an owner's number (2 steps) or to a saved search (the
    wish first, then the phone and the code: 3 steps)."""

    phone_url: str
    code_url: str
    back_url: str  # the phone step's Back
    why_key: str
    step: int  # the phone step's number; the code is the next one
    total: int


def _contact_flow(public_id: str, via: str) -> Flow:
    base = f"/homes/{public_id}/contact/"
    return Flow(
        phone_url=f"{base}?via={via}&change=1",
        code_url=f"{base}code/?via={via}",
        back_url=f"/homes/{public_id}/",
        why_key="login.phone.why",
        step=1,
        total=2,
    )


def _wish_flow(query: str) -> Flow:
    return Flow(
        phone_url=f"/tell-me/phone/?{query}",
        code_url=f"/tell-me/code/?{query}",
        back_url=f"/tell-me/?{query}",
        why_key="login.phone.why_alert",
        step=2,
        total=3,
    )


def _shown(public_id: str) -> Listing | None:
    return (
        Listing.objects.for_seekers()
        .select_related("home__locality", "lister")
        .filter(public_id=public_id)
        .first()
    )


def _via(request: HttpRequest) -> str:
    via = request.GET.get("via") or request.POST.get("via")
    return via if via in ContactChannel.values else ContactChannel.CALL


def _steps(n: int, total: int, lang: str) -> dict:
    return {
        "bars": [i < n for i in range(total)],
        "words": t("common.step", lang, n=n, total=total),
    }


def _error_words(error: otp_login.LoginError, lang: str) -> str:
    """The deck's words for a login error (copy deck §11, keyed by the API's error codes)."""
    if error.retry_after is not None and error.code == "otp_cooldown":
        return t("error.otp_cooldown", lang, seconds=error.retry_after)
    return t(f"error.{error.code}", lang)


def _page(
    request: HttpRequest,
    template: str,
    lang: str,
    chosen: bool,
    *,
    status: int = 200,
    script: bool = False,
    **context,
) -> HttpResponse:
    words = common_words(request, lang)
    words.update(context)
    response = render(request, template, words, status=status)
    return _finish(request, response, lang, chosen, forms=True, script=script, private=True)


# --- The two steps every flow shares -----------------------------------------------------------
def _phone_page(
    request, lang, chosen, flow: Flow, *, value="", field_error="", box_error="", status=200
):
    return _page(
        request, "seeker/phone.html", lang, chosen, status=status,
        flow=flow,
        back_words=t("common.back", lang),
        steps=_steps(flow.step, flow.total, lang),
        title=t("login.phone.title", lang),
        why=t(flow.why_key, lang),
        label=t("login.phone.label", lang),
        value=value,
        field_error=field_error,
        box_error=box_error,
        private_words=t("login.phone.private", lang),
        send=t("login.phone.send", lang),
        demo_hint=t("demo.phone_hint", lang) if settings.DEMO_MODE else "",
    )  # fmt: skip


def _code_page(request, lang, chosen, flow: Flow, phone: str, *, error="", tries=None, status=200):
    wait = contact.resend_wait(phone)
    return _page(
        request, "seeker/code.html", lang, chosen, status=status, script=True,
        flow=flow,
        back_words=t("common.back", lang),
        steps=_steps(flow.step + 1, flow.total, lang),
        title=t("login.code.title", lang),
        sent=t("login.code.sent", lang, phone=contact.spaced(phone)),
        code_label=t("login.code.label", lang),
        digits=CODE_DIGITS,
        notice=settings.PRIVACY_NOTICE_VERSION,
        auto=t("login.code.auto", lang),
        error=error,
        tries=t("login.code.tries_left", lang, n=tries) if tries else "",
        wait=wait,
        wait_words=t("login.code.resend_in", lang, seconds=wait),
        wait_pattern=t("login.code.resend_in", lang, seconds="#"),
        resend=t("login.code.resend", lang),
        change=t("login.code.change_number", lang),
        agree=t("login.code.agree", lang),
        go=t("common.continue", lang),
        # Demo mode only: the code is never sent, so it shows here (ADR-0010 D-55).
        demo_code=(code := waiting_code(phone)) and t("demo.code", lang, code=code),
        demo_code_note=t("demo.code_note", lang),
    )  # fmt: skip


def _send_code(request: HttpRequest, lang: str, chosen: bool, flow: Flow) -> HttpResponse:
    raw = request.POST.get("phone", "")[:20]
    try:
        phone = normalize_indian_phone(raw)
    except ValidationError:
        return _phone_page(
            request, lang, chosen, flow, value=raw, field_error=t("error.invalid_phone", lang)
        )
    if not OtpRequestThrottle().allow_request(request, None):
        return _phone_page(
            request, lang, chosen, flow, value=raw, box_error=t("error.throttled", lang),
            status=429,
        )  # fmt: skip
    try:
        otp_login.request_code(phone, language=lang)
    except otp_login.CodeCooldownError:
        if contact.pending_phone(request) == phone:
            return SeeOther(flow.code_url)  # back from the code step: that code still works
        return _phone_page(
            request, lang, chosen, flow, value=raw,
            box_error=t("error.otp_cooldown", lang, seconds=contact.resend_wait(phone)),
            status=429,
        )  # fmt: skip
    except otp_login.LoginError as error:
        return _phone_page(
            request, lang, chosen, flow, value=raw, box_error=_error_words(error, lang)
        )
    contact.remember_phone(request, phone)
    return SeeOther(flow.code_url)


def _resend(request, lang, chosen, flow: Flow, phone: str) -> HttpResponse:
    if not OtpRequestThrottle().allow_request(request, None):
        return _code_page(
            request, lang, chosen, flow, phone, error=t("error.throttled", lang), status=429
        )
    try:
        otp_login.request_code(phone, language=lang)
    except otp_login.LoginError as error:
        return _code_page(request, lang, chosen, flow, phone, error=_error_words(error, lang))
    return SeeOther(flow.code_url)


def _check_code(request, lang, chosen, flow: Flow, phone: str):
    """The user on a right code (signed in now), or the page to show."""
    if not OtpVerifyThrottle().allow_request(request, None):
        return _code_page(
            request, lang, chosen, flow, phone, error=t("error.throttled", lang), status=429
        )
    code = "".join(ch for ch in request.POST.get("code", "") if ch.isdigit())
    if len(code) != CODE_DIGITS:  # nothing to check: no try is used up
        return _code_page(request, lang, chosen, flow, phone, error=t("error.otp_wrong", lang))
    try:
        result = otp_login.verify_code(
            phone, code, privacy_notice_version=request.POST.get("notice", "")
        )
    except otp_login.LoginError as error:
        return _code_page(
            request, lang, chosen, flow, phone, error=_error_words(error, lang),
            tries=error.extra.get("attempts_left"),
        )  # fmt: skip
    # A new session id and a new CSRF token (no session fixation); a staff session ends here.
    login(request, result.user)
    # Not the phone code again for every visit: the seeker stays signed in (P4-I12).
    request.session.set_expiry(settings.SEEKER_SESSION_DAYS * 24 * 3600)
    contact.forget_phone(request)
    return result.user


# --- The owner's number (P4-I04) ----------------------------------------------------------------
def _number_page(request, lang, chosen, listing: Listing, seeker, via: str) -> HttpResponse:
    try:
        number = contact.reveal(seeker, listing, via)
    except contact.DailyLimitError:
        return _page(
            request, "seeker/limit.html", lang, chosen, status=429,
            back_href=f"/homes/{listing.public_id}/",
            back_words=t("common.back", lang),
            title=t("contact.limit_title", lang),
            body=t("contact.limit_body", lang, n=settings.SEEKER_NUMBERS_PER_DAY),
            ask=t("help.title", lang),
        )  # fmt: skip
    home = listing.home
    bhk = t(f"choice.bhk.{home.bhk}", lang)
    digits = number.phone.removeprefix("+")
    text = t("contact.whatsapp_text", lang, bhk=bhk, area=home.locality.name)
    role = t(f"choice.lister_role.{number.role}", lang)
    title_key = {"broker": "contact.title_broker", "caretaker": "contact.title_caretaker"}.get(
        number.role, "contact.title"
    )
    buttons = []
    if number.call:
        buttons.append(
            {"kind": "call", "href": f"tel:{number.phone}", "text": t("contact.call_now", lang)}
        )
    if number.whatsapp:
        buttons.append(
            {
                "kind": "chat",
                "href": f"https://wa.me/{digits}?{urlencode({'text': text}, quote_via=quote)}",
                "text": t("contact.whatsapp", lang),
            }
        )
    demo_home = listing.source == Source.DEMO
    # Chat (D-68): the questions people ask first, typed for them; WhatsApp opens with one.
    asks = []
    if number.whatsapp:
        for key in ("free", "rent", "visit"):
            words = t(f"contact.ask.{key}_text", lang, bhk=bhk, area=home.locality.name)
            asks.append(
                {
                    "text": t(f"contact.ask.{key}", lang),
                    "href": ""
                    if demo_home
                    else f"https://wa.me/{digits}?{urlencode({'text': words}, quote_via=quote)}",
                }
            )
    if demo_home:  # a drawn sample home: its number is made up, so nothing to call (D-57)
        buttons = []
    if via == ContactChannel.WHATSAPP:  # the button the seeker tapped comes first
        buttons.sort(key=lambda b: b["kind"] != "chat")
    for n, button in enumerate(buttons):
        button["main"] = n == 0
        button["style"] = (
            ("btn-call" if button["kind"] == "call" else "btn-primary") if n == 0 else ""
        )
    return _page(
        request, "seeker/number.html", lang, chosen,
        back_href=f"/homes/{listing.public_id}/",
        back_words=t("common.back", lang),
        title=t(title_key, lang),
        number=contact.spaced(number.phone),
        who=f"{number.name} · {role}" if number.name else role,
        safety_title=t("contact.safety_title", lang),
        safety_money=t("contact.safety_money", lang),
        safety_report=t("contact.safety_report", lang),
        your_number=t("contact.your_number", lang),
        left=(
            t("contact.limit", lang, n=number.left_today)
            if number.left_today
            else t("contact.limit_last", lang)
        ),
        buttons=buttons,
        asks=asks,
        asks_title=t("contact.ask.title", lang),
        demo_note=t("demo.calls_off", lang) if demo_home else "",
    )  # fmt: skip


@require_http_methods(["GET", "POST"])
def contact_phone(request: HttpRequest, public_id: str) -> HttpResponse:
    """F2-06 (or, signed in, F2-08). Only for a home seekers may see, with a channel allowed."""
    lang, chosen = choose_language(request)
    listing = _shown(public_id)
    if listing is None:
        return gone(request, lang, chosen)
    if not any(contact.channels(listing)):  # the owner allowed no number: we connect them
        return SeeOther(f"/homes/{public_id}/#help")
    via = _via(request)
    flow = _contact_flow(public_id, via)
    if request.method == "POST":
        return _send_code(request, lang, chosen, flow)
    seeker = contact.seeker_of(request)
    if seeker is not None and "change" not in request.GET:
        return _number_page(request, lang, chosen, listing, seeker, via)
    pending = contact.pending_phone(request)
    return _phone_page(request, lang, chosen, flow, value=pending[-10:] if pending else "")


@require_http_methods(["GET", "POST"])
def contact_code(request: HttpRequest, public_id: str) -> HttpResponse:
    """F2-07 / F2-09: the code; a right code signs the seeker in and opens the number."""
    lang, chosen = choose_language(request)
    listing = _shown(public_id)
    if listing is None:
        return gone(request, lang, chosen)
    via = _via(request)
    flow = _contact_flow(public_id, via)
    phone = contact.pending_phone(request)
    if phone is None:
        return SeeOther(flow.phone_url)
    if request.method == "GET":
        return _code_page(request, lang, chosen, flow, phone)
    if request.POST.get("action") == "resend":
        return _resend(request, lang, chosen, flow, phone)
    outcome = _check_code(request, lang, chosen, flow, phone)
    if isinstance(outcome, HttpResponse):
        return outcome
    return SeeOther(f"/homes/{public_id}/contact/?via={via}")


# --- "Tell me when one comes" (P4-I14) ----------------------------------------------------------
def _wish_search(request: HttpRequest) -> tuple[Search, str]:
    search = Search.from_query(request.GET)
    return search, contact.wish_query(search)


@require_http_methods(["GET", "POST"])
def tell_me(request: HttpRequest) -> HttpResponse:
    """F2-11: what we look for, the seeker's yes to WhatsApp messages, where they work."""
    lang, chosen = choose_language(request)
    search, query = _wish_search(request)
    seeker = contact.seeker_of(request)
    work = request.POST.get("work", "")[:80] if request.method == "POST" else ""
    error = ""
    if request.method == "POST":
        if request.POST.get("yes") == "1":
            if seeker is not None:
                wish = contact.save_wish(seeker, query, work)
                return SeeOther(f"/my-searches/?saved={wish.public_id}")
            contact.remember_wish(request, query, work)
            return SeeOther(_wish_flow(query).phone_url)
        error = t("alert.say_yes_needed", lang)
    elif (pending := contact.pending_wish(request)) and pending[0] == query:
        work = pending[1]
    return _page(
        request, "seeker/tell_me.html", lang, chosen,
        back_href=f"/homes/?{query}",
        back_words=t("common.back", lang),
        steps=_steps(1, 3, lang) if seeker is None else None,
        title=t("seeker.empty.alert", lang),
        summary=search.summary(lang),
        yes=t("alert.say_yes", lang),
        error=error,
        only_this=t("alert.only_this", lang),
        work_label=t("alert.work", lang),
        work_hint=t("alert.work_hint", lang),
        work=work,
        save=t("alert.save", lang),
    )  # fmt: skip


def _wish_or_back(request: HttpRequest) -> tuple[Flow, str] | HttpResponse:
    _search, query = _wish_search(request)
    pending = contact.pending_wish(request)
    if pending is None or pending[0] != query:
        return SeeOther(f"/tell-me/?{query}")  # the wish comes first
    return _wish_flow(query), query


@require_http_methods(["GET", "POST"])
def tell_me_phone(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    found = _wish_or_back(request)
    if isinstance(found, HttpResponse):
        return found
    flow, _query = found
    if request.method == "POST":
        return _send_code(request, lang, chosen, flow)
    pending = contact.pending_phone(request)
    return _phone_page(request, lang, chosen, flow, value=pending[-10:] if pending else "")


@require_http_methods(["GET", "POST"])
def tell_me_code(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    found = _wish_or_back(request)
    if isinstance(found, HttpResponse):
        return found
    flow, query = found
    phone = contact.pending_phone(request)
    if phone is None:
        return SeeOther(flow.phone_url)
    if request.method == "GET":
        return _code_page(request, lang, chosen, flow, phone)
    if request.POST.get("action") == "resend":
        return _resend(request, lang, chosen, flow, phone)
    _query, work = contact.pending_wish(request)  # read before the sign-in changes the session
    outcome = _check_code(request, lang, chosen, flow, phone)
    if isinstance(outcome, HttpResponse):
        return outcome
    wish = contact.save_wish(outcome, query, work)
    contact.forget_wish(request)
    return SeeOther(f"/my-searches/?saved={wish.public_id}")


@require_http_methods(["GET"])
def my_searches(request: HttpRequest) -> HttpResponse:
    """F2-12: the searches we look for this seeker, each with Stop."""
    lang, chosen = choose_language(request)
    seeker = contact.seeker_of(request)
    wishes = (
        list(
            SavedSearch.objects.filter(user=seeker, stopped_at=None)
            .select_related("locality")
            .order_by("-created_at")
        )
        if seeker
        else []
    )
    rows = [
        {
            "id": w.public_id,
            "summary": Search.from_query(QueryDict(w.query)).summary(lang),
            "since": t(
                "alert.since", lang, date=day_month(timezone.localtime(w.created_at).date(), lang)
            ),
            "work": w.work_place,
        }
        for w in wishes
    ]
    saved = request.GET.get("saved")
    note = ""
    if seeker and saved and any(w.public_id == saved for w in wishes):
        note = t("alert.saved", lang, phone=contact.spaced(seeker.phone))
    elif request.GET.get("stopped") == "1":
        note = t("alert.stopped", lang)
    return _page(
        request, "seeker/my_searches.html", lang, chosen,
        title=t("alert.list_title", lang),
        note=note,
        rows=rows,
        none=t("alert.none", lang) if not rows else "",
        stop=t("alert.stop", lang),
        search=t("alert.search", lang),
    )  # fmt: skip


@require_POST
def stop_search(request: HttpRequest, public_id: str) -> HttpResponse:
    seeker = contact.seeker_of(request)
    if seeker is not None and contact.stop_wish(seeker, public_id):
        return SeeOther("/my-searches/?stopped=1")
    return SeeOther("/my-searches/")
