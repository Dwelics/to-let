"""The website's two "tell us" pages (no script; POST forms with the CSRF token):

- /homes/<id>/report/: what is wrong with this home (P4-I08). Anyone may report, signed in or
  not; "They asked for money first" pauses the home at once.
- /list-your-home/: an owner leaves their number and says yes to our call (P4-I15).
Both are limited per address, so nobody can flood the back office.
"""

from __future__ import annotations

from urllib.parse import quote, urlencode

from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from apps.core.phone import mask_phone, normalize_indian_phone
from apps.core.words import t
from apps.inbox import service
from apps.inbox.models import ReportReason
from apps.listings.models import Bhk, Listing, ListingType, Locality
from apps.seeker.contact import seeker_of
from apps.seeker.views import _chips, _finish, choose_language, common_words, gone

REPORTS_PER_HOUR = 10  # [E] per address
CALL_REQUESTS_PER_HOUR = 5  # [E] per address


def _page(request, template: str, lang: str, chosen: bool, *, status: int = 200, **context):
    words = common_words(request, lang)
    words.update(context)
    response = render(request, template, words, status=status)
    return _finish(request, response, lang, chosen, forms=True, private=True)


@require_http_methods(["GET", "POST"])
def report(request: HttpRequest, public_id: str) -> HttpResponse:
    lang, chosen = choose_language(request)
    listing = Listing.objects.for_seekers().filter(public_id=public_id).first()
    if listing is None:
        return gone(request, lang, chosen)
    error = ""
    reason = request.POST.get("reason", "")
    if request.method == "POST":
        if service.too_many(request, "report", limit=REPORTS_PER_HOUR):
            error = t("error.throttled", lang)
        elif reason not in ReportReason.values:
            error = t("report.choose", lang)
        else:
            filed = service.file_report(
                listing,
                reason=reason,
                note=request.POST.get("note", ""),
                reporter=seeker_of(request),
            )
            return _page(
                request, "inbox/report_done.html", lang, chosen,
                title=t("report.done.title", lang),
                ref=t("report.done.ref", lang, ref=filed.public_id),
                money=t("report.done.money", lang) if filed.paused_home else "",
                lost_money=(
                    t("report.done.lost_money", lang) if reason == ReportReason.MONEY else ""
                ),
                next_words=t("report.done.next", lang),
                back=t("report.done.back", lang),
            )  # fmt: skip
    return _page(
        request, "inbox/report.html", lang, chosen, status=400 if error else 200,
        title=t("report.page_title", lang),
        question=t("report.title", lang),
        reasons=_chips(
            "reason",
            [(value, t(f"report.reason.{value}", lang)) for value in ReportReason.values],
            reason,
        ),
        more=t("report.more.title", lang),
        optional=t("report.more.optional", lang),
        note=request.POST.get("note", ""),
        send=t("report.send", lang),
        error=error,
        back_href=f"/homes/{listing.public_id}/",
        back_words=t("common.back", lang),
    )  # fmt: skip


def _areas() -> list[Locality]:
    return list(
        Locality.objects.filter(is_active=True, parent__isnull=False).order_by("name")
    ) or list(Locality.objects.filter(is_active=True).order_by("name"))


@require_http_methods(["GET", "POST"])
def list_home(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    areas = _areas()
    form = request.POST
    errors: dict[str, str] = {}
    if request.method == "POST":
        try:
            phone = normalize_indian_phone(form.get("phone", ""))
        except ValidationError, ValueError:
            errors["phone"] = t("owner.phone_wrong", lang)
        if form.get("yes") != "1":
            errors["yes"] = t("owner.yes_needed", lang)
        if not errors and service.too_many(request, "call-me", limit=CALL_REQUESTS_PER_HOUR):
            errors["form"] = t("error.throttled", lang)
        if not errors:
            area = next((a for a in areas if a.slug == form.get("area")), None)
            _lead, created = service.request_call(
                phone=phone,
                name=form.get("name", ""),
                locality=area,
                listing_type=form.get("type", "") if form.get("type") in ListingType.values else "",
                bhk=form.get("bhk", "") if form.get("bhk") in Bhk.values else "",
                language=lang,
            )
            return _page(
                request, "inbox/list_home_done.html", lang, chosen,
                title=t("owner.thanks_title", lang),
                body=t("owner.thanks_body", lang, phone=mask_phone(phone)),
                again=t("owner.too_many", lang) if not created else "",
                see_free=t("seeker.see_free", lang),
            )  # fmt: skip
    site = request.build_absolute_uri("/list-your-home/")
    share = "https://wa.me/?" + urlencode(
        {"text": f"{t('owner.share_text', lang)} {site}"}, quote_via=quote
    )
    return _page(
        request, "inbox/list_home.html", lang, chosen, status=400 if errors else 200,
        title=t("owner.title", lang),
        lead=t("owner.lead", lang),
        # Quicker for many owners: post it themselves with one video (ADR-0011).
        post={
            "title": t("owner.post.title", lang),
            "body": t("owner.post.body", lang),
            "go": t("owner.post.go", lang),
            "href": "/post/phone/?as=owner",
        },
        steps=[t("owner.step_call", lang), t("owner.step_visit", lang), t("owner.step_week", lang)],
        area_label=t("owner.area", lang),
        areas=_chips("area", [(a.slug, a.name) for a in areas], form.get("area", "")),
        kind_label=t("ask.rent_or_lease", lang),
        kinds=_chips(
            "type",
            [(v, t(f"choice.listing_type.{v}", lang)) for v in ListingType.values],
            form.get("type", ""),
        ),
        size_label=t("seeker.start.size", lang),
        sizes=_chips(
            "bhk", [(v, t(f"choice.bhk.{v}", lang)) for v in Bhk.values], form.get("bhk", "")
        ),
        name_label=t("owner.name", lang),
        phone_label=t("owner.phone", lang),
        yes_words=t("owner.yes", lang),
        send=t("owner.send", lang),
        share_words=t("owner.share", lang),
        share_href=share,
        name=form.get("name", ""),
        phone=form.get("phone", ""),
        yes=form.get("yes") == "1",
        errors=errors,
    )  # fmt: skip
