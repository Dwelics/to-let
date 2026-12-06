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
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django.utils.csp import CSP
from django.views.decorators.http import require_safe

from apps.core.icons import svg
from apps.core.words import DEFAULT_LANGUAGE, LANGUAGES, t
from apps.listings.models import Bhk, Listing, ListingType, Locality, TenantType
from apps.seeker import around, seen
from apps.seeker import search as finder
from apps.seeker.area_map import draw_overview
from apps.seeker.page import home_page, share_href, share_title
from apps.seeker.saved import saved_ids

LANG_COOKIE = "lang"
LANG_COOKIE_AGE = 365 * 24 * 3600
# Day or night (D-68): `?theme=light` / `?theme=dark` (the top bar's sun or moon) is kept in a
# cookie like the language, and the server writes it on <html>, so a page never flashes.
THEME_COOKIE = "theme"
THEMES = ("dark", "light")
DEFAULT_THEME = "dark"
OSM_COPYRIGHT = "https://www.openstreetmap.org/copyright"


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def seeker_csp(
    forms: bool = False, script: bool = False, fetch: bool = False
) -> dict[str, list[str]]:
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
    if fetch:  # Watch's Save without a reload (ADR-0010 D-54): our own address only
        policy["connect-src"] = [CSP.SELF]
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


def choose_theme(request: HttpRequest) -> str:
    asked = request.GET.get("theme")
    if asked in THEMES:
        return asked
    remembered = request.COOKIES.get(THEME_COOKIE)
    return remembered if remembered in THEMES else DEFAULT_THEME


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
    fetch: bool = False,
    private: bool = False,
) -> HttpResponse:
    response._csp_config = seeker_csp(
        forms, script, fetch
    )  # read by ContentSecurityPolicyMiddleware
    if private:
        # A phone number is on the page (the seeker's own, or the owner's): never kept by the
        # browser's cache or anything in between (P4-I04).
        add_never_cache_headers(response)
    else:
        # Fresh every time: a home leaves the moment its owner's answer is too old or rented.
        response["Cache-Control"] = "no-cache"
    patch_vary_headers(response, ("Cookie", "Accept-Language"))
    if request.GET.get("theme") in THEMES:
        response.set_cookie(
            THEME_COOKIE,
            request.GET["theme"],
            max_age=LANG_COOKIE_AGE,
            samesite="Lax",
            secure=request.is_secure(),
            httponly=True,
        )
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


def _followup(request: HttpRequest, lang: str) -> str:
    from apps.seeker import followup  # its models import this module's neighbours
    from apps.seeker.contact import seeker_of

    seeker = seeker_of(request)
    if seeker is None or request.path.startswith("/me/called/"):
        return ""
    return t("called.nudge", lang) if followup.waiting(seeker) else ""


# The phone's bottom bar (ADR-0011): (name, address, icon, words). "post" is the + in the middle.
TABS = (
    ("watch", "/", "play_circle", "seeker.nav.watch"),
    ("search", "/find/", "search", "seeker.nav.search"),
    ("post", "/post/", "add", "seeker.nav.post"),
    ("saved", "/saved/", "favorite", "seeker.nav.saved"),
    ("me", "/me/", "person", "seeker.nav.me"),
)


def tab_items(lang: str) -> list[dict]:
    return [
        {"name": name, "href": href, "svg": svg(icon), "words": t(key, lang)}
        for name, href, icon, key in TABS
    ]


def _demo_ribbon(request: HttpRequest, lang: str) -> dict:
    if not settings.DEMO_MODE:
        return {}
    from apps.demo import tour  # the demo app builds on this one: only in demo mode

    state = tour.of(request)
    if not state.started:
        return {"words": t("seeker.demo.ribbon", lang), "go": t("demo.title", lang)}
    now = state.current
    if now is None:
        return {"words": t("demo.tour.ribbon_done", lang), "go": t("demo.title", lang)}
    n, total = tour.STEPS.index(now) + 1, len(tour.STEPS)
    return {
        "words": t("demo.tour.ribbon", lang, n=n, total=total),
        "go": t(f"demo.tour.{now}.title", lang),
    }


def common_words(request: HttpRequest, lang: str) -> dict:
    other = "kn" if lang == "en" else "en"
    # The switch keeps the search's choices (P4-I02): the same address in the other language.
    kept = request.GET.copy()
    kept["lang"] = other
    kept.pop("theme", None)
    theme = choose_theme(request)
    other_theme = "light" if theme == "dark" else "dark"
    for_theme = request.GET.copy()
    for_theme.pop("lang", None)
    for_theme["theme"] = other_theme
    return {
        "lang": lang,
        "switch_href": f"{request.path}?{kept.urlencode()}",
        "switch_words": t("common.lang_switch", lang),
        "theme": theme,
        "theme_switch": {
            "href": f"{request.path}?{for_theme.urlencode()}",
            "words": t(f"common.theme.{other_theme}", lang),
            "icon": svg("wb_sunny" if other_theme == "light" else "nights_stay"),
        },
        "help_words": t("common.help", lang),
        "help": help_links(lang),
        # "What happened?" a day after a call (P4-I05): a box on the signed-in seeker's pages.
        "followup": _followup(request, lang),
        # Demo mode only (the ribbon on every page, ADR-0010 D-55): the way back to Try To-Let,
        # naming the tour's step (ADR-0011 §4).
        "demo_ribbon": _demo_ribbon(request, lang),
        # The way around the website: in the top bar on a wide screen, and at a page's foot.
        "nav": {
            "watch": t("seeker.nav.watch", lang),
            "saved": t("seeker.nav.saved", lang),
            "find": t("seeker.nav.find", lang),
            "around": t("seeker.nav.around", lang),
            "chats": t("seeker.nav.chats", lang),
            "about": t("seeker.foot.about", lang),
            "credit": t("map.credit", lang),
            # The pages trust needs (P4-I12), in the Help sheet and the page's foot.
            "privacy": t("foot.privacy", lang),
            "terms": t("foot.terms", lang),
            "safety": t("foot.safety", lang),
            "grievance": t("foot.grievance", lang),
            "help_page": t("foot.help", lang),
            "account": t("nav.account", lang),
            "list_home": t("foot.list_home", lang),
            # Post a home (ADR-0011): the phone's bottom bar, and a button in the wide top bar.
            "tabs": t("seeker.nav.tabs", lang),
            "tab_items": tab_items(lang),
            "post_wide": t("seeker.nav.post_wide", lang),
        },
        "osm_copyright": OSM_COPYRIGHT,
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
            # The area and what is around it (Session 021).
            "around": svg("explore"),
            # Watch and the saved homes (ADR-0010 D-53, D-54).
            "saved_nav": svg("favorite"),
            "add": svg("add"),
            # Bengaluru's areas, near me, chats, views, Premium, selling (D-68).
            "near_me": svg("near_me"),
            "pin": svg("pin_drop"),
            "chats": svg("forum"),
            "eye": svg("visibility"),
            "premium": svg("workspace_premium"),
            "bolt": svg("bolt"),
            "sell": svg("sell"),
            "land": svg("landscape"),
            "edit_place": svg("edit_location_alt"),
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
        # The demo page (demo mode only, ADR-0010).
        "Disallow: /demo/",
        "Disallow: /saved/",
        "Disallow: /me/",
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
        # The way on: the homes free now, first (ADR-0010; old WhatsApp links land here).
        see_free=t("seeker.see_free", lang),
        alert=t("seeker.empty.alert", lang),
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
    context["icons"].update(saved_on=svg("favorite.fill"), share=svg("share"))
    context.update(
        page=page,
        home_public_id=listing.public_id,
        saved=listing.public_id in saved_ids(request),
        share_href=share_href(share_title(listing, lang), canonical, lang),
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
            "section_near": t("listing.section.near", lang),
            "near_note": t("listing.near_note", lang),
            "not_checked": t("place.not_checked", lang),
            "more_area": t("listing.more_area", lang),
            "save": t("save.button", lang),
            "saved": t("save.done", lang),
            "share": t("share.button", lang),
        },
        # Public places near the home's masked point (OpenStreetMap; never from the pin).
        near=around.near_home(listing.home, lang),
        area_href=_area_href(listing.home.locality),
        featured=t("premium.tag", lang) if listing.is_featured() else "",
    )
    # The eye (D-68): this visit counts once a day; the page shows the count with it.
    cookie = seen.visit(request, listing)
    total = seen.views_of([listing.pk]).get(listing.pk, 0)
    context["views"] = seen.views_words(total, lang) if total else ""
    response = render(request, "seeker/home.html", context)
    seen.remember(request, response, cookie)
    return _finish(request, response, lang, chosen, forms=True)


def _area_href(locality: Locality) -> str:
    """The area page of a home's locality: the pilot area, or one of its parts; "" otherwise."""
    if locality.slug == around.PILOT_AREA:
        return "/around/"
    if locality.parent is not None and locality.parent.slug == around.PILOT_AREA:
        return f"/around/{locality.slug}/"
    return ""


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
    find = template.startswith("seeker/find")
    # The start's place box asks our own address for areas while a person types (D-68).
    start = template == "seeker/find.html"
    return _finish(request, response, lang, chosen, forms=find, script=start, fetch=start)


def where_words(lang: str, **values) -> dict:
    """The place box's words (parts/where.html), with what it holds now."""
    return {
        "label": t("seeker.where.label", lang),
        "placeholder": t("seeker.where.placeholder", lang),
        "near": t("seeker.where.near", lang),
        "near_you": t("seeker.where.near_you", lang),
        "finding": t("seeker.where.finding", lang),
        "denied": t("seeker.where.denied", lang),
        **values,
    }


# India's big cities on the start (D-69): one tap opens their homes, or "none yet".
POPULAR_AREAS = (
    "bengaluru-karnataka", "mumbai-maharashtra", "delhi-delhi", "hyderabad-telangana",
    "chennai-tamil-nadu", "pune-maharashtra", "kolkata-west-bengal", "ahmedabad-gujarat",
    "jaipur-rajasthan", "lucknow-uttar-pradesh", "kochi-kerala", "mysuru-karnataka",
)  # fmt: skip


def popular_areas(s: finder.Search, lang: str) -> dict:
    found = {a.slug: a for a in Locality.objects.filter(slug__in=POPULAR_AREAS, is_active=True)}
    areas = []
    for slug in POPULAR_AREAS:
        area = found.get(slug)
        if area is None:
            continue
        search = finder.Search(listing_type=s.listing_type, area=area)
        n = search.homes().count()
        areas.append(
            {
                "name": area.label(lang),
                "href": f"/homes/?{search.query(page=1)}",
                "count": finder.homes_words(n, lang) if n else "",
            }
        )
    return {
        "title": t("seeker.popular.title", lang),
        "areas": areas,
        "note": t("seeker.popular.note", lang),
    }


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
        # From Watch's filter pill: "Show homes" goes back to Watch (ADR-0010 D-53).
        find_action="/" if request.GET.get("view") == "watch" else reverse("seeker-results"),
        title=t("seeker.start.title", lang),
        kind_label=t("seeker.start.kind", lang),
        kinds=_chips("type", kinds, s.listing_type),
        size_label=t("seeker.start.size", lang),
        sizes=_chips("bhk", [*sizes, ("", t("seeker.start.any", lang))], s.bhk or ""),
        budget_groups=[
            {"kind": kind, "label": t(label, lang), "chips": budgets[kind]}
            for kind, label in ((ListingType.RENT, "seeker.start.budget"),
                                (ListingType.LEASE, "seeker.start.budget_lease"),
                                (ListingType.SALE, "seeker.start.budget_sale"))
        ],
        keep={k: v for k, v in s.params().items() if k in ("deposit", "who")},
        where=where_words(
            lang,
            text=s.place_words(lang),
            area=s.area.slug if s.area else "",
            pin=s.pin or "",
            near_value=s.params().get("near", ""),
        ),
        show=t("seeker.start.show", lang),
        promise=t("seeker.start.promise", lang),
        popular=popular_areas(s, lang),
        **_start_extras(lang),
    )  # fmt: skip


HOW_STEPS = (("find", "signpost"), ("ask", "update"), ("call", "call"))


def _start_extras(lang: str) -> dict:
    """Under the questions: how To-Let works, in three steps (true with no home at all, so the
    first page is never empty)."""
    return {
        "how": {
            "title": t("seeker.how.title", lang),
            "steps": [
                {
                    "svg": svg(icon),
                    "title": t(f"seeker.how.{key}_title", lang),
                    "body": t(f"seeker.how.{key}_body", lang),
                }
                for key, icon in HOW_STEPS
            ],
        },
    }


# "More choices" keeps the first questions' answers as hidden fields.
KEPT_BY_MORE = ("type", "bhk", "max", "area", "pin", "near")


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
        keep={k: v for k, v in s.params().items() if k in KEPT_BY_MORE},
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


def _empty(
    request: HttpRequest, lang: str, chosen: bool, s: finder.Search, *, tab: str = "search"
) -> HttpResponse:
    """F2-10: why, the nearest searches with counts, and one main action. `tab`: the bottom
    bar's tab of the page that found nothing (Watch or Search)."""
    return _search_page(
        request, "seeker/empty.html", lang, chosen,
        tab=tab,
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
        # Near me, or an area that is a point: the nearest first (D-68).
        order=t("seeker.results.order_near" if s.by_distance() else "seeker.results.order", lang),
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
    drawing = draw_overview(root, spots)
    return _search_page(
        request, "seeker/results_map.html", lang, chosen,
        **_results_words(s, lang, len(homes), "map"),
        drawing=drawing,
        sectors_note=t("seeker.map.sectors", lang) if drawing and drawing.labels else "",
        area_links=area_links,
        map_note=t("seeker.map.note", lang),
        map_credit=t("map.credit", lang),
        osm_copyright=OSM_COPYRIGHT,
    )  # fmt: skip


# --- Around the area (Session 021, D-52): public places from OpenStreetMap ---------------------
@require_safe
def around_area(request: HttpRequest, area: str | None = None) -> HttpResponse:
    """What is around the pilot area, or around one of its parts: metro stations, bus stops,
    hospitals, schools, shops, parks, PGs. OpenStreetMap's public data (ODbL, credited), shipped
    as a file: no query for the places, nothing personal, and not homes on To-Let. A wrong
    address goes to the whole area's page (never a dead end), in the language chosen."""
    lang, chosen = choose_language(request)
    root = around.pilot_area()
    here = root
    if area is not None:
        here = None
        if root is not None and area != root.slug:
            here = Locality.objects.filter(slug=area, parent=root, is_active=True).first()
        if here is None:
            target = reverse("seeker-around") + (f"?lang={lang}" if chosen else "")
            return _finish(request, redirect(target), lang, chosen)
    parts = list(root.children.filter(is_active=True).order_by("name")) if root else []
    whole = here is None or here == root
    slugs = None if root is None else ({here.slug} if not whole else around.area_slugs(root))
    search = finder.Search(area=None if whole else here)
    chips = [{"href": "/around/", "text": t("seeker.around.all", lang), "on": whole}]
    chips += [
        {
            "href": f"/around/{part.slug}/",
            # "HSR Layout Sector 2" -> "Sector 2": the page's title names the layout already.
            "text": part.name.removeprefix(root.name).strip() or part.name,
            "on": part == here,
        }
        for part in parts
    ]
    drawing = draw_overview(root, [], chosen=here)
    return _search_page(
        request, "seeker/around.html", lang, chosen,
        # The whole area in the deck's words (as in the top bar); a part by its map name.
        title=(
            t("seeker.nav.around", lang) if whole
            else t("seeker.around.title", lang, area=here.name)
        ),
        intro=t("seeker.around.intro", lang),
        pick=t("seeker.around.pick", lang),
        chips=chips if parts else [],
        drawing=drawing,
        sectors_note=t("seeker.map.sectors", lang) if drawing and drawing.labels else "",
        groups=around.groups(slugs, lang),
        none=t("seeker.around.none", lang),
        not_checked=t("place.not_checked", lang),
        map_credit=t("map.credit", lang),
        homes_words=(
            t("seeker.around.homes", lang, area=here.name) if here
            else t("seeker.start.show", lang)
        ),
        homes_href=f"/homes/?{search.query(page=1)}",
    )  # fmt: skip
