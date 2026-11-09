"""A home's page for seekers: /homes/<public_id>/ (P4-I01, ADR-0009).

Drawn on the server, with no script at all: it opens fast on a cheap phone, a WhatsApp link
shows a preview (the Open Graph tags), and it can't run anything it didn't ship. The photo
strip scrolls by itself (CSS), "What this means" is a <details>, and Help is a sheet that opens
with the page's #help address (CSS :target).

Only a home that seekers may see answers (`Listing.objects.for_seekers()`): published, free,
the owner's answer under 7 days old, and a broker's fee known. Every other address, also one
that never existed, gets the same "not shown now" page with 404, so nobody can tell a hidden
home from a made-up address.

Language (D-21): `?lang=kn` / `?lang=en` (the switch on the page) wins and is remembered in a
cookie; then the cookie; then the browser's languages; English otherwise.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_vary_headers
from django.utils.csp import CSP
from django.views.decorators.http import require_safe

from apps.core.icons import svg
from apps.core.words import DEFAULT_LANGUAGE, LANGUAGES, t
from apps.listings.models import Listing
from apps.seeker.page import home_page

LANG_COOKIE = "lang"
LANG_COOKIE_AGE = 365 * 24 * 3600
OSM_COPYRIGHT = "https://www.openstreetmap.org/copyright"


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def seeker_csp() -> dict[str, list[str]]:
    """No script, no frame, no form, no fetch: our stylesheets, and pictures and the video from
    our storage (the links point there, ADR-0004)."""
    storage = _origin(settings.S3_PUBLIC_ENDPOINT_URL)
    media = [storage] if storage else []
    return {
        "default-src": [CSP.NONE],
        "style-src": [CSP.SELF],
        "img-src": [CSP.SELF, *media],
        "media-src": media or [CSP.NONE],
        "base-uri": [CSP.NONE],
        "form-action": [CSP.NONE],
        "frame-ancestors": [CSP.NONE],
    }


def choose_language(request: HttpRequest) -> tuple[str, bool]:
    """(language, whether the visitor just chose it)."""
    asked = request.GET.get("lang")
    if asked in LANGUAGES:
        return asked, True
    remembered = request.COOKIES.get(LANG_COOKIE)
    if remembered in LANGUAGES:
        return remembered, False
    for part in request.headers.get("Accept-Language", "").split(","):
        code = part.split(";")[0].strip().lower().split("-")[0]
        if code in LANGUAGES:
            return code, False
    return DEFAULT_LANGUAGE, False


def help_links(lang: str) -> dict:
    """The Help sheet: our number for a call and WhatsApp (when set), and our hours."""
    phone = settings.SEEKER_HELP_PHONE
    digits = "".join(ch for ch in phone if ch.isdigit())
    return {
        "title": t("help.title", lang),
        "call": t("help.call", lang),
        "whatsapp": t("help.whatsapp", lang),
        "hours": t("help.hours", lang),
        "close": t("common.close", lang),
        "tel": f"tel:+{digits}" if digits else "",
        "wa": f"https://wa.me/{digits}" if digits else "",
    }


def _finish(request: HttpRequest, response: HttpResponse, lang: str, chosen: bool) -> HttpResponse:
    response._csp_config = seeker_csp()  # read by ContentSecurityPolicyMiddleware
    # Fresh every time: a home leaves the moment its owner's answer is too old or it is rented.
    response["Cache-Control"] = "no-cache"
    patch_vary_headers(response, ("Cookie", "Accept-Language"))
    if chosen:
        response.set_cookie(
            LANG_COOKIE,
            lang,
            max_age=LANG_COOKIE_AGE,
            samesite="Lax",
            secure=request.is_secure(),
            httponly=True,
        )
    return response


def common_words(request: HttpRequest, lang: str) -> dict:
    other = "kn" if lang == "en" else "en"
    return {
        "lang": lang,
        "switch_href": f"{request.path}?lang={other}",
        "switch_words": t("common.lang_switch", lang),
        "help_words": t("common.help", lang),
        "help": help_links(lang),
        # Icons the templates draw by name (the tags and buttons carry their own).
        "icons": {
            "translate": svg("translate"),
            "help": svg("help"),
            "close": svg("close"),
            "call": svg("call"),
            "chat": svg("chat"),
            "support_agent": svg("support_agent"),
            "trust": svg("check_circle.fill"),
            "warn": svg("warning"),
            "info": svg("info"),
            "calendar": svg("calendar_month"),
            "place": svg("location_on"),
            "person": svg("person"),
            "play": svg("play_circle"),
            "photos": svg("photo_library"),
            "flag": svg("flag"),
        },
    }


# For search engines: homes' pages may be read; the staff screens and the API not. The back
# office's address (DJANGO_ADMIN_URL) is never written here: it stays unknown.
ROBOTS = "\n".join(
    ["User-agent: *", "Disallow: /team/", "Disallow: /review/", "Disallow: /api/", ""]
)


@require_safe
def robots_txt(request: HttpRequest) -> HttpResponse:
    return HttpResponse(ROBOTS, content_type="text/plain; charset=utf-8")


@require_safe
def home(request: HttpRequest, public_id: str) -> HttpResponse:
    lang, chosen = choose_language(request)
    listing = (
        Listing.objects.for_seekers()
        .select_related("home__locality__parent")
        .filter(public_id=public_id)
        .first()
    )
    context = common_words(request, lang)
    if listing is None:
        context.update(
            title=t("seeker.gone.title", lang),
            body=t("seeker.gone.body", lang),
            ask=t("seeker.gone.ask", lang),
        )
        response = render(request, "seeker/gone.html", context, status=404)
        return _finish(request, response, lang, chosen)

    page = home_page(listing, lang)
    canonical = request.build_absolute_uri(request.path)
    context.update(
        page=page,
        canonical=canonical,
        alternates=[(code, f"{canonical}?lang={code}") for code in LANGUAGES],
        og_locale="kn_IN" if lang == "kn" else "en_IN",
        words={
            "section_who": t("listing.section.who", lang),
            "section_home": t("listing.section.home", lang),
            "section_water": t("listing.section.water", lang),
            "section_parking": t("listing.section.parking", lang),
            "section_costs": t("listing.section.costs", lang),
            "section_visit": t("listing.section.visit", lang),
            "section_place": t("listing.section.place", lang),
            "explain_title": t("trust.explain_title", lang),
            "area_note": t("listing.area_note", lang),
            "map_note": t("seeker.map.note", lang),
            "map_credit": t("map.credit", lang),
            "report": t("listing.report", lang),
        },
        osm_copyright=OSM_COPYRIGHT,
    )
    response = render(request, "seeker/home.html", context)
    return _finish(request, response, lang, chosen)
