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
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django.utils.csp import CSP
from django.views.decorators.http import require_safe

from apps.core.icons import svg
from apps.core.words import DEFAULT_LANGUAGE, LANGUAGES, t
from apps.listings.models import Bhk, Listing, ListingType, TenantType
from apps.seeker import search as finder
from apps.seeker.area_map import draw_overview
from apps.seeker.page import home_page

LANG_COOKIE = "lang"
LANG_COOKIE_AGE = 365 * 24 * 3600
OSM_COPYRIGHT = "https://www.openstreetmap.org/copyright"


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def seeker_csp(forms: bool = False, script: bool = False) -> dict[str, list[str]]:
    """No script, no frame, no fetch: our stylesheets, and pictures and the video from our
    storage (the links point there, ADR-0004). Forms only where a page has one (the search's
    GET forms, P4-I02; the phone code, P4-I04), and only to our own address. Script only on the
    code page, and only our own file (WebOTP, ADR-0009 §2.10)."""
    storage = _origin(settings.S3_PUBLIC_ENDPOINT_URL)
    media = [storage] if storage else []
    policy = {
        "default-src": [CSP.NONE],
        "style-src": [CSP.SELF],
        "img-src": [CSP.SELF, *media],
        "media-src": media or [CSP.NONE],
        "base-uri": [CSP.NONE],
        "form-action": [CSP.SELF] if forms else [CSP.NONE],
        "frame-ancestors": [CSP.NONE],
    }
    if script:
        policy["script-src"] = [CSP.SELF]
    return policy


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


def _finish(
    request: HttpRequest,
    response: HttpResponse,
    lang: str,
    chosen: bool,
    forms: bool = False,
    *,
    script: bool = False,
    private: bool = False,
) -> HttpResponse:
    response._csp_config = seeker_csp(forms, script)  # read by ContentSecurityPolicyMiddleware
    if private:
        # A phone number is on the page (the seeker's own, or the owner's): never kept by the
        # browser's cache or anything in between (P4-I04).
        add_never_cache_headers(response)
    else:
        # Fresh every time: a home leaves the moment its owner's answer is too old or rented.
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
    # The switch keeps the search's choices (P4-I02): the same address in the other language.
    kept = request.GET.copy()
    kept["lang"] = other
    return {
        "lang": lang,
        "switch_href": f"{request.path}?{kept.urlencode()}",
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
            "search": svg("search"),
            "edit": svg("edit"),
            "tune": svg("tune"),
            "list": svg("list"),
            "map": svg("map"),
            "update": svg("update"),
            "bell": svg("notifications"),
            "search_off": svg("search_off"),
            "check": svg("check"),
            "forward": svg("arrow_forward"),
            "rent": svg("home"),
            "lease": svg("key"),
            # The phone code and the owner's number (P4-I04), "Tell me when" (P4-I14).
            "back": svg("arrow_back"),
            "send": svg("send"),
            "lock": svg("lock"),
            "phone": svg("smartphone"),
            "seen": svg("visibility"),
            "error": svg("error"),
            "again": svg("refresh"),
            "unticked": svg("radio_button_unchecked"),
            "done": svg("task_alt"),
            "stop": svg("block"),
        },
    }


# For search engines: homes' pages may be read; the staff screens and the API not. The back
# office's address (DJANGO_ADMIN_URL) is never written here: it stays unknown.
ROBOTS = "\n".join(
    [
        "User-agent: *",
        "Disallow: /team/",
        "Disallow: /review/",
        "Disallow: /api/",
        # The phone-code steps and a seeker's own saved searches (P4-I04, P4-I14).
        "Disallow: /homes/*/contact/",
        "Disallow: /tell-me/",
        "Disallow: /my-searches/",
        "",
    ]
)


def gone(request: HttpRequest, lang: str, chosen: bool) -> HttpResponse:
    """ "This home is not shown now", 404: the same for a hidden home and a made-up address."""
    context = common_words(request, lang)
    context.update(
        title=t("seeker.gone.title", lang),
        body=t("seeker.gone.body", lang),
        ask=t("seeker.gone.ask", lang),
    )
    response = render(request, "seeker/gone.html", context, status=404)
    return _finish(request, response, lang, chosen)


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
    if listing is None:
        return gone(request, lang, chosen)

    context = common_words(request, lang)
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


# --- Search (P4-I02, ADR-0009 §2.9): plain GET forms, no script --------------------------------
def _chips(
    name: str, options: list[tuple[str, str]], chosen: str | None, prefix: str = ""
) -> list[dict]:
    """Radio buttons drawn as chips (CSS: the input's :checked + its label)."""
    return [
        {"id": f"{prefix or name}-{value or 'any'}", "name": name, "value": value, "text": text,
         "checked": value == chosen}
        for value, text in options
    ]  # fmt: skip


def _search_page(request: HttpRequest, template: str, lang: str, chosen: bool, **context):
    words = common_words(request, lang)
    words.update(context)
    response = render(request, template, words)
    return _finish(request, response, lang, chosen, forms=template.startswith("seeker/find"))


@require_safe
def find(request: HttpRequest) -> HttpResponse:
    """F2-01: rent or lease, how big, up to how much; one button (three questions, SC-3)."""
    lang, chosen = choose_language(request)
    s = finder.Search.from_query(request.GET)
    kinds = [(v, t(f"choice.listing_type.{v}", lang)) for v in ListingType.values]
    sizes = [(v, t(f"choice.bhk.{v}", lang)) for v in Bhk.values]
    budgets = {
        kind: _chips(
            "max",
            [(str(b), finder.amount_words(b, kind, lang)) for b in finder.BUDGETS[kind]]
            + [("", t("seeker.start.any", lang))],
            # Both groups share the name "max": only the chosen kind's group has a choice.
            str(s.max_amount or "") if s.listing_type == kind else None,
            prefix=f"max-{kind}",
        )
        for kind in ListingType.values
    }
    return _search_page(
        request, "seeker/find.html", lang, chosen,
        title=t("seeker.start.title", lang),
        kind_label=t("ask.rent_or_lease", lang),
        kinds=_chips("type", kinds, s.listing_type),
        size_label=t("seeker.start.size", lang),
        sizes=_chips("bhk", [*sizes, ("", t("seeker.start.any", lang))], s.bhk or ""),
        budget_groups=[
            {"kind": kind, "label": t(label, lang), "chips": budgets[kind]}
            for kind, label in ((ListingType.RENT, "seeker.start.budget"),
                                (ListingType.LEASE, "seeker.start.budget_lease"))
        ],
        keep={k: v for k, v in s.params().items() if k in ("deposit", "who", "area")},
        show=t("seeker.start.show", lang),
        promise=t("seeker.start.promise", lang),
    )  # fmt: skip


@require_safe
def find_more(request: HttpRequest) -> HttpResponse:
    """More choices: deposit up to (rent only) and who will live there; the first three
    choices ride along as hidden fields."""
    lang, chosen = choose_language(request)
    s = finder.Search.from_query(request.GET)
    deposits = None
    if s.listing_type == ListingType.RENT:
        deposits = _chips(
            "deposit",
            [(str(d), finder.money(d, lang)) for d in finder.DEPOSIT_BUDGETS]
            + [("", t("seeker.start.any", lang))],
            str(s.max_deposit or ""),
        )
    who = _chips(
        "who",
        [(v, t(f"choice.tenant_type.{v}", lang)) for v in TenantType.values]
        + [("", t("seeker.start.any", lang))],
        s.tenant or "",
    )
    return _search_page(
        request, "seeker/find_more.html", lang, chosen,
        title=t("seeker.results.more_choices", lang),
        summary=s.summary(lang),
        deposit_label=t("seeker.start.deposit", lang),
        deposits=deposits,
        who_label=t("seeker.start.who", lang),
        who=who,
        keep={k: v for k, v in s.params().items() if k in ("type", "bhk", "max", "area")},
        show=t("seeker.start.show", lang),
    )  # fmt: skip


def _results_words(s: finder.Search, lang: str, total: int, view: str) -> dict:
    return {
        "s": s,
        "title": (
            t("seeker.results.title_one", lang)
            if total == 1
            else t("seeker.results.title", lang, n=total)
        ),
        "summary": s.summary(lang),
        "change": t("common.change", lang),
        "change_href": f"/find/?{s.query(page=1)}",
        "more_choices": t("seeker.results.more_choices", lang),
        "more_href": f"/find/more/?{s.query(page=1)}",
        "promise": t("seeker.start.promise", lang),
        "list_words": t("seeker.results.list", lang),
        "map_words": t("seeker.results.map", lang),
        "list_href": f"/homes/?{s.query(page=1)}",
        "map_href": f"/homes/map/?{s.query(page=1)}",
        "view": view,
    }


def _empty(request: HttpRequest, lang: str, chosen: bool, s: finder.Search) -> HttpResponse:
    """F2-10: why, the nearest searches with counts, and one main action."""
    return _search_page(
        request, "seeker/empty.html", lang, chosen,
        summary=s.summary(lang),
        change=t("common.change", lang),
        change_href=f"/find/?{s.query(page=1)}",
        title=t("seeker.empty.title", lang),
        body=s.empty_body(lang),
        try_words=t("seeker.empty.try", lang),
        options=s.nearby(lang),
        alert=t("seeker.empty.alert", lang),
        alert_href=f"/tell-me/?{s.query(page=1)}",
        alert_note=t("seeker.empty.alert_note", lang),
    )  # fmt: skip


@require_safe
def results(request: HttpRequest) -> HttpResponse:
    """F2-02: the homes that match, the newest owner's answer first; F2-10 when none does."""
    lang, chosen = choose_language(request)
    s = finder.Search.from_query(request.GET)
    homes = s.homes().select_related("home__locality")
    total = homes.count()
    if total == 0:
        return _empty(request, lang, chosen, s)
    start = (s.page - 1) * finder.PER_PAGE
    page = list(homes[start : start + finder.PER_PAGE])
    more = start + finder.PER_PAGE < total
    return _search_page(
        request, "seeker/results.html", lang, chosen,
        **_results_words(s, lang, total, "list"),
        cards=finder.cards(page, lang),
        see=t("seeker.results.see", lang),
        order=t("seeker.results.order", lang),
        more_words=t("seeker.results.more", lang) if more else "",
        more_page_href=f"/homes/?{s.query(page=s.page + 1)}" if more else "",
    )  # fmt: skip


@require_safe
def results_map(request: HttpRequest) -> HttpResponse:
    """F2-03: a circle with a count for each ~500 m cell (close cells merge), never a pin; a
    circle opens the list of its area. Drawn on the server like a home's area (no tiles, no
    script)."""
    lang, chosen = choose_language(request)
    s = finder.Search.from_query(request.GET)
    homes = list(s.homes().select_related("home__locality__parent"))
    if not homes:
        return _empty(request, lang, chosen, s)
    spots = [
        (point, radius, f"/homes/?{s.query(area=locality, page=1)}", finder.homes_words(n, lang))
        for point, n, locality, radius in finder.cells(homes)
    ]
    roots = [h.home.locality.parent or h.home.locality for h in homes]
    root = max(set(roots), key=roots.count)
    by_area: dict = {}
    for h in homes:
        by_area.setdefault(h.home.locality, []).append(h)
    area_links = [
        {
            "href": f"/homes/?{s.query(area=area, page=1)}",
            "text": f"{area.name}: {finder.homes_words(len(found), lang)}",
        }
        for area, found in sorted(by_area.items(), key=lambda item: item[0].name)
    ]
    return _search_page(
        request, "seeker/results_map.html", lang, chosen,
        **_results_words(s, lang, len(homes), "map"),
        drawing=draw_overview(root, spots),
        area_links=area_links,
        map_note=t("seeker.map.note", lang),
        map_credit=t("map.credit", lang),
        osm_copyright=OSM_COPYRIGHT,
    )  # fmt: skip
