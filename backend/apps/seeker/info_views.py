"""The pages trust needs, and a seeker's own account (P4-I12, plan M11; ADR-0010 D-60).

- /privacy/ (the privacy notice, versioned by PRIVACY_NOTICE_VERSION; marked not final while
  it is a draft), /terms/ (terms and the rules for homes), /safety/ (fraud and safety), the
  complaints officer /grievance/ (IT Rules 2021), /help/ (questions, and our numbers).
- /me/: the signed-in seeker's masked number, their messages about new homes, Sign out and
  "Delete my account" (apps/accounts/deletion.py; every login ends). Staff use their own
  screens: their account is never deleted here.
English and Kannada, no script; the forms post to our own address with the CSRF token.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth import logout
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.accounts.deletion import delete_account
from apps.core.phone import mask_phone
from apps.core.words import ago, t
from apps.listings.models import Listing
from apps.seeker import followup
from apps.seeker.contact import seeker_of
from apps.seeker.models import CallAnswer, ContactReveal
from apps.seeker.page import price_lines
from apps.seeker.views import _finish, choose_language, common_words


def _info(request: HttpRequest, title_key: str, sections: list[dict], **extra) -> HttpResponse:
    lang, chosen = choose_language(request)
    words = common_words(request, lang)
    words.update(
        title=t(title_key, lang),
        sections=[
            {
                "title": t(s["title"], lang) if s.get("title") else "",
                "lines": [t(key, lang, **s.get("values", {})) for key in s.get("lines", [])],
                "bullets": s.get("bullets", False),
            }
            for s in sections
        ],
        **{k: (v(lang) if callable(v) else v) for k, v in extra.items()},
    )
    response = render(request, "seeker/info.html", words)
    return _finish(request, response, lang, chosen)


def notice_is_final() -> bool:
    version = settings.PRIVACY_NOTICE_VERSION
    return not (version.startswith("dev-") or "draft" in version)


@require_safe
def privacy(request: HttpRequest) -> HttpResponse:
    return _info(
        request,
        "privacy.title",
        [
            {"lines": ["privacy.version"], "values": {"version": settings.PRIVACY_NOTICE_VERSION}},
            {"title": "privacy.who_title", "lines": ["privacy.who_body"]},
            {
                "title": "privacy.what_title",
                "bullets": True,
                "lines": [
                    "privacy.what_phone",
                    "privacy.what_seen",
                    "privacy.what_wish",
                    "privacy.what_saved",
                    "privacy.what_owner",
                    "privacy.what_not",
                ],
            },
            {"title": "privacy.why_title", "lines": ["privacy.why_body"]},
            {"title": "privacy.keep_title", "lines": ["privacy.keep_body"]},
            {"title": "privacy.rights_title", "lines": ["privacy.rights_body"]},
            {"lines": ["privacy.age", "privacy.changes"]},
        ],
        warning=lambda lang: "" if notice_is_final() else t("privacy.draft", lang),
    )


@require_safe
def terms(request: HttpRequest) -> HttpResponse:
    return _info(
        request,
        "terms.title",
        [
            {"lines": ["terms.free"]},
            {
                "bullets": True,
                "lines": ["terms.real", "terms.broker", "terms.fair", "terms.respect"],
            },
            {"lines": ["terms.agreement"]},
        ],
    )


@require_safe
def safety(request: HttpRequest) -> HttpResponse:
    return _info(
        request,
        "safety.title",
        [
            {
                "bullets": True,
                "lines": [
                    "safety.pay",
                    "safety.papers",
                    "safety.visit",
                    "safety.agreement",
                    "safety.report",
                ],
            },
            {"lines": ["report.done.lost_money"]},
        ],
    )


@require_safe
def grievance(request: HttpRequest) -> HttpResponse:
    officer = []
    if settings.GRIEVANCE_OFFICER_NAME:
        officer.append(("grievance.name", {"name": settings.GRIEVANCE_OFFICER_NAME}))
        if settings.GRIEVANCE_OFFICER_EMAIL:
            officer.append(("grievance.email", {"email": settings.GRIEVANCE_OFFICER_EMAIL}))
        if settings.GRIEVANCE_OFFICER_PHONE:
            officer.append(("grievance.phone", {"phone": settings.GRIEVANCE_OFFICER_PHONE}))
    sections = [{"lines": ["grievance.body"]}]
    sections += [{"lines": [key], "values": values} for key, values in officer]
    if not officer:
        sections.append({"lines": ["grievance.pending"]})
    return _info(request, "grievance.title", sections)


@require_safe
def help_page(request: HttpRequest) -> HttpResponse:
    questions = ("free", "fresh", "number", "owner", "delete")
    return _info(
        request,
        "faq.title",
        [{"title": f"faq.{q}_q", "lines": [f"faq.{q}_a"]} for q in questions],
        show_help=True,
    )


# --- The seeker's own account -----------------------------------------------------------------


@require_safe
def account(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    seeker = seeker_of(request)
    words = common_words(request, lang)
    words.update(
        title=t("account.title", lang),
        signed_in=t("account.signed_in", lang, phone=mask_phone(seeker.phone)) if seeker else "",
        none=t("account.none", lang),
        alerts=t("account.alerts", lang),
        called=t("called.title", lang),
        sign_out=t("account.sign_out", lang),
        delete=t("account.delete", lang),
        notice=(
            t("account.deleted", lang)
            if "deleted" in request.GET
            else t("account.signed_out", lang)
            if "out" in request.GET
            else ""
        ),
    )
    response = render(request, "seeker/account.html", words)
    return _finish(request, response, lang, chosen, forms=True, private=True)


@require_POST
def sign_out(request: HttpRequest) -> HttpResponse:
    if seeker_of(request) is not None:
        logout(request)
    return redirect("/me/?out=1")


@require_http_methods(["GET", "POST"])
def delete(request: HttpRequest) -> HttpResponse:
    seeker = seeker_of(request)
    if seeker is None:
        if request.user.is_authenticated:  # staff: their account is removed by an admin
            raise Http404
        return redirect("/me/")
    if request.method == "POST":
        delete_account(seeker)
        logout(request)
        return redirect("/me/?deleted=1")
    lang, chosen = choose_language(request)
    words = common_words(request, lang)
    words.update(
        title=t("account.delete_title", lang),
        body=t("account.delete_body", lang),
        yes=t("account.delete_yes", lang),
        back=t("common.back", lang),
    )
    response = render(request, "seeker/delete.html", words)
    return _finish(request, response, lang, chosen, forms=True, private=True)


# --- What happened? (P4-I05) ---------------------------------------------------------------------


@require_safe
def called(request: HttpRequest) -> HttpResponse:
    seeker = seeker_of(request)
    if seeker is None:
        return redirect("/me/")
    lang, chosen = choose_language(request)
    now = timezone.now()
    homes = []
    for reveal, outcome in followup.called_homes(seeker, now):
        listing = reveal.listing
        price, _more = price_lines(listing, lang)
        homes.append(
            {
                "public_id": listing.public_id,
                "title": f"{price} · {t(f'choice.bhk.{listing.home.bhk}', lang)} · "
                f"{listing.home.locality.name}",
                "seen": t("called.seen", lang, when=ago(reveal.created_at, lang, now)),
                "said": (
                    t("called.said", lang, answer=t(f"called.{outcome.answer}", lang))
                    if outcome
                    else ""
                ),
            }
        )
    words = common_words(request, lang)
    words.update(
        title=t("called.title", lang),
        ask=t("called.ask", lang),
        answers=[(value, t(f"called.{value}", lang)) for value in CallAnswer.values],
        homes=homes,
        none=t("called.none", lang),
        thanks=t("called.thanks", lang) if "thanks" in request.GET else "",
    )
    response = render(request, "seeker/called.html", words)
    return _finish(request, response, lang, chosen, forms=True, private=True)


@require_POST
def answer_call(request: HttpRequest, public_id: str) -> HttpResponse:
    seeker = seeker_of(request)
    if seeker is None:
        return redirect("/me/")
    listing = Listing.objects.filter(public_id=public_id).first()
    answer = request.POST.get("answer", "")
    if listing is None or answer not in CallAnswer.values:
        return redirect("/me/called/")
    try:
        followup.record_answer(seeker, listing, answer)
    except PermissionError:
        return redirect("/me/called/")
    return redirect(f"/me/called/?thanks=1#h-{public_id}")


# --- Chats (D-68): the owners a person asked for, newest first ------------------------------------


CHATS_SHOWN = 30


@require_safe
def chats(request: HttpRequest) -> HttpResponse:
    """The homes whose owner's number this person got (the phone code), newest first. A row
    opens that home's number page again: the questions to ask on WhatsApp, Call. The rows
    show no number (the number page keeps its own daily rule)."""
    lang, chosen = choose_language(request)
    seeker = seeker_of(request)
    now = timezone.now()
    rows = []
    if seeker is not None:
        latest: dict[int, ContactReveal] = {}
        reveals = (
            ContactReveal.objects.filter(user=seeker)
            .select_related("listing__home__locality")
            .order_by("-created_at")[:200]
        )
        for reveal in reveals:
            latest.setdefault(reveal.listing_id, reveal)
        open_ids = set(
            Listing.objects.for_seekers().filter(pk__in=list(latest)).values_list("pk", flat=True)
        )
        for listing_id, reveal in list(latest.items())[:CHATS_SHOWN]:
            listing = reveal.listing
            price, _more = price_lines(listing, lang)
            rows.append(
                {
                    "public_id": listing.public_id,
                    "title": f"{t(f'choice.bhk.{listing.home.bhk}', lang)} · "
                    f"{listing.home.locality.name}",
                    "price": price,
                    "seen": t("called.seen", lang, when=ago(reveal.created_at, lang, now)),
                    "href": f"/homes/{listing.public_id}/contact/?via=whatsapp"
                    if listing_id in open_ids
                    else "",
                }
            )
    words = common_words(request, lang)
    words.update(
        title=t("chats.title", lang),
        lead=t("chats.lead", lang),
        rows=rows,
        none=t("chats.none", lang) if seeker is not None else t("chats.signed_out", lang),
        open_words=t("chats.open", lang),
        gone_words=t("chats.gone", lang),
        find_words=t("seeker.see_free", lang),
    )
    response = render(request, "seeker/chats.html", words)
    return _finish(request, response, lang, chosen, private=True)
