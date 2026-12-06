"""Watch at `/` and the saved homes at `/saved/` (ADR-0010 D-53, D-54).

Watch is the only seeker page besides the code page that runs a script (static/seeker/
reels.js): it plays the home in view and saves without a reload. Without the script the page
still works: the videos have their own controls, Save is a form, Share is a WhatsApp link.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST, require_safe

from apps.core.icons import svg
from apps.core.words import t
from apps.listings.models import Listing
from apps.seeker import saved, seen, watch
from apps.seeker import search as finder
from apps.seeker.views import _empty, _finish, choose_language, common_words

ICONS = {
    "save": "favorite",
    "saved": "favorite.fill",
    "share": "share",
    "details": "info",
    "sound": "volume_up",
    "tune": "tune",
    "list": "list",
    "down": "arrow_downward",
    "play": "play_circle",
    "bell": "notifications",
    "edit": "edit",
    "trust": "check_circle.fill",
    "old": "update",
    "forward": "arrow_forward",
    "eye": "visibility",
    "premium": "workspace_premium",
}


def _site(request: HttpRequest) -> str:
    return request.build_absolute_uri("/").rstrip("/")


@require_safe
def watch_page(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    s = finder.Search.from_query(request.GET)
    homes = s.homes().select_related("home__locality__parent", "lister")
    start = (s.page - 1) * watch.PER_PAGE
    page = list(homes[start : start + watch.PER_PAGE + 1])
    if not page and s.page == 1:
        return _empty(request, lang, chosen, s, tab="watch")
    more = len(page) > watch.PER_PAGE
    reels = watch.reels(
        page[: watch.PER_PAGE], lang, saved=set(saved.saved_ids(request)), site=_site(request)
    )
    words = common_words(request, lang)
    words["icons"].update({name: svg(icon) for name, icon in ICONS.items()})
    words.update(
        title=t("watch.title", lang),
        reels=reels,
        here=request.get_full_path(),
        pill=s.summary(lang),
        pill_href=f"/find/?{s.query(page=1)}&view=watch",
        list_href=f"/homes/?{s.query(page=1)}",
        list_words=t("seeker.results.list", lang),
        next_href=f"/?{s.query(page=s.page + 1)}" if more else "",
        more_words=t("seeker.results.more", lang),
        end_title=t("watch.end_title", lang),
        end_body=t("watch.end_body", lang),
        alert=t("seeker.empty.alert", lang),
        alert_href=f"/tell-me/?{s.query(page=1)}",
        change=t("watch.change", lang),
        hint=t("watch.hint", lang),
        hint_wide=t("watch.hint_wide", lang),
        save=t("save.button", lang),
        saved_words=t("save.done", lang),
        share=t("share.button", lang),
        details=t("watch.details", lang),
        sound=t("watch.sound", lang),
        play_pattern=t("watch.play", lang, n="#"),
        demo_tag=t("seeker.demo.tag", lang),
        featured_tag=t("premium.tag", lang),
        saved_href="/saved/",
        saved_nav=t("seeker.nav.saved", lang),
    )
    response = render(request, "seeker/watch.html", words)
    return _finish(
        request, response, lang, chosen, forms=True, script=True, fetch=True, private=True
    )


def _back(request: HttpRequest, public_id: str) -> str:
    """Where a Save without the script returns: the page it came from (ours only)."""
    back = request.POST.get("next", "")
    if back.startswith("/") and url_has_allowed_host_and_scheme(
        back, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return back
    return f"/homes/{public_id}/"


@require_POST
def seen_reel(request: HttpRequest, public_id: str) -> HttpResponse:
    """Watch says a reel was watched (2 s on screen, static/seeker/reels.js): it counts like an
    opened home page, once a day for this browser (D-68)."""
    listing = Listing.objects.for_seekers().filter(public_id=public_id).first()
    response = HttpResponse(status=204)
    if listing is not None:
        seen.remember(request, response, seen.visit(request, listing))
    response["Cache-Control"] = "no-store"
    return response


@require_POST
def save(request: HttpRequest, public_id: str) -> HttpResponse:
    """Save a home, or take it out of the saved ones (a toggle). Only a home seekers may see
    now can be added; one already saved can always be taken out."""
    shown = Listing.objects.for_seekers().filter(public_id=public_id).exists()
    ids, now_saved = saved.toggle(saved.saved_ids(request), public_id, may_add=shown)
    if request.headers.get("Accept", "").startswith("application/json"):
        response: HttpResponse = JsonResponse({"saved": now_saved})
    else:
        response = redirect(_back(request, public_id))
    saved.remember(request, response, ids)
    response["Cache-Control"] = "no-store"
    return response


@require_safe
def saved_list(request: HttpRequest) -> HttpResponse:
    """The homes saved in this browser: the ones shown now as cards, the rest as "not shown
    now" (rented, or not confirmed lately), each with Remove."""
    lang, chosen = choose_language(request)
    ids = saved.saved_ids(request)
    shown = {
        listing.public_id: listing
        for listing in Listing.objects.for_seekers()
        .filter(public_id__in=ids)
        .select_related("home__locality")
    }
    in_order = [shown[i] for i in ids if i in shown]
    # Each card with its home's public id (the Remove button's address).
    cards = list(zip(finder.cards(in_order, lang), [x.public_id for x in in_order], strict=True))
    words = common_words(request, lang)
    words.update(
        title=t("saved.title", lang),
        note=t("saved.note", lang),
        none=t("saved.none", lang),
        cards=cards,
        gone=[i for i in ids if i not in shown],
        gone_words=t("seeker.gone.title", lang),
        see=t("seeker.results.see", lang),
        remove=t("save.remove", lang),
        watch_href="/",
        watch_words=t("seeker.see_free", lang),
    )
    response = render(request, "seeker/saved.html", words)
    return _finish(request, response, lang, chosen, forms=True, private=True)
