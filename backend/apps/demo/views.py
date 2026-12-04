"""/demo/, "Try To-Let": the whole story in five steps, the visitor's own home moving through
it (ADR-0011 §4, apps/demo/tour.py), then the rest of the team's screens, with one-tap sign-in
(ADR-0010 D-55). Only while demo mode is on; otherwise these addresses don't exist (404). No
passwords: the demo's staff accounts have none (apps/demo/staff.py).

On a public demo server (DEMO_KEY set) the one-tap sign-in also needs the demo key once per
browser: /demo/?key=<key> remembers it in the session.
"""

from __future__ import annotations

import hmac

from django.conf import settings
from django.contrib.auth import login
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_POST, require_safe

from apps.core import audit
from apps.core.icons import svg
from apps.core.words import t
from apps.demo import tour as tour_state
from apps.demo.staff import ROLES, demo_staff, screen_of
from apps.listings.models import Listing, Source
from apps.seeker.views import _finish, choose_language, common_words

KEY_SESSION = "demo_key_ok"
SIGN_IN_BACKEND = "apps.accounts.staff_signin.GuardedModelBackend"


def _demo_only() -> None:
    if not settings.DEMO_MODE:
        raise Http404


def _key_needed(request: HttpRequest) -> bool:
    return bool(settings.DEMO_KEY) and not request.session.get(KEY_SESSION)


# Each step's picture (simplicity standard §4): find, the To-Let board, WhatsApp, the check, live.
STEP_ICONS = {
    "find": "search",
    "post": "signpost",
    "owner": "chat",
    "review": "fact_check",
    "live": "visibility",
}


def _steps(tour: tour_state.Tour, lang: str) -> list[dict]:
    """The five steps, each with what it says, where its button goes and how far it is."""
    done, now = tour.done, tour.current
    post = tour.post
    home = post.listing.public_id if post else ""
    steps = []
    for n, key in enumerate(tour_state.STEPS, start=1):
        step = {
            "n": n,
            "key": key,
            "title": t(f"demo.tour.{key}.title", lang),
            "body": t(f"demo.tour.{key}.body", lang),
            "icon": svg(STEP_ICONS[key]),
            "state": "done" if done[key] else ("now" if key == now else "later"),
            "href": f"/demo/tour/{key}/",
            "go": t(f"demo.tour.{key}.go", lang),
            "note": "",
            "home": "",
        }
        if key == "post" and tour.said_no:
            step["state"] = "now"
            step["note"] = t("demo.tour.owner.said_no", lang)
        if key == "review":
            step["href"] = ""  # a form: the one-tap sign-in as the reviewer, opening this home
            step["home"] = home
            if done["review"] and not tour.shown_by_a_person:
                step["note"] = t("demo.tour.review.at_once", lang)
            elif done["owner"] and not done["review"] and post and not post.problems:
                step["note"] = t("demo.tour.review.waiting", lang)
        steps.append(step)
    return steps


@require_safe
def try_page(request: HttpRequest) -> HttpResponse:
    _demo_only()
    given = request.GET.get("key", "")
    if given and settings.DEMO_KEY:
        if hmac.compare_digest(given.encode(), settings.DEMO_KEY.encode()):
            request.session[KEY_SESSION] = True
        return redirect("demo-try")  # the key never stays in the address bar or the history
    lang, chosen = choose_language(request)
    demo_homes = Listing.objects.for_seekers().filter(source=Source.DEMO)
    count = demo_homes.count()
    first = demo_homes.order_by("-last_confirmed_at").first()
    try:
        owner_page = reverse("owner-list")
    except NoReverseMatch:
        owner_page = ""
    words = common_words(request, lang)
    staff = [
        {
            "role": role,
            "title": t(spec.words, lang),
            "body": t(f"demo.{role}.body", lang),
            "go": t(f"demo.{role}.go", lang),
            "icon": {"field": "photos", "reviewer": "check", "office": "list"}[role],
        }
        for role, spec in ROLES.items()
    ]
    signed_in_as = ""
    if request.user.is_authenticated and request.user.username in {
        spec.username for spec in ROLES.values()
    }:
        role = next(r for r, s in ROLES.items() if s.username == request.user.username)
        signed_in_as = t("demo.signed_in", lang, who=t(ROLES[role].words, lang))
    tour = tour_state.of(request)
    steps = _steps(tour, lang)
    now = next((s for s in steps if s["state"] == "now"), None)
    words.update(
        title=t("demo.title", lang),
        lead=t("demo.tour.lead", lang),
        # The guide's words: hello, or well done at the end (D-67).
        hello=t("demo.tour.hello", lang) if now else t("demo.tour.hello_done", lang),
        steps=steps,
        progress={
            "done": sum(1 for s in steps if s["state"] == "done"),
            "total": len(steps),
            "words": t("common.step", lang, n=now["n"], total=len(steps)) if now else "",
        },
        all_done=now is None,
        all_done_words=t("demo.tour.all_done", lang),
        done_words=t("demo.tour.done", lang),
        again_words=t("demo.tour.again", lang),
        started=tour.started,
        more_words=t("demo.tour.more", lang),
        homes=t("demo.homes", lang, n=count) if count else t("demo.homes_none", lang),
        how=t("demo.how", lang),
        staff=staff,
        key_needed=_key_needed(request),
        key_title=t("demo.key.title", lang),
        key_body=t("demo.key.body", lang),
        signed_in_as=signed_in_as,
        owner={
            "title": t("demo.owner.title", lang),
            "body": t("demo.owner.body", lang),
            "go": t("demo.owner.list", lang) if owner_page else t("demo.owner.go", lang),
            "href": owner_page or (f"/homes/{first.public_id}/" if first else ""),
            # Post a home, and the owner's phone that answers on WhatsApp (ADR-0011).
            "post": t("demo.owner.post", lang),
            "phone": t("demo.owner.phone", lang),
        },
        dev=settings.DEBUG,
        dev_words={
            "title": t("demo.dev.title", lang),
            "health": t("demo.dev.health", lang),
        },
    )
    response = render(request, "demo/try.html", words)
    return _finish(request, response, lang, chosen, forms=True, private=True)


@require_POST
def sign_in(request: HttpRequest, role: str) -> HttpResponse:
    """One tap: sign in as the demo teammate of this role, then open their screen."""
    _demo_only()
    if role not in ROLES:
        raise Http404
    if _key_needed(request):
        return redirect("demo-try")
    key_ok = bool(request.session.get(KEY_SESSION))
    user = demo_staff(role)
    login(request, user, backend=SIGN_IN_BACKEND)  # a new session: keep the key's mark
    if key_ok:
        request.session[KEY_SESSION] = True
    audit.record(actor=user, action="demo.signin", target=user, note=role)
    home = request.POST.get("home", "")
    if role == "reviewer" and tour_state.PUBLIC_ID.match(home):
        # The tour's step 4: the review screen opens the visitor's own home.
        return redirect(f"{screen_of(role)}#home={home}")
    return redirect(screen_of(role))


# --- The tour's buttons (apps/demo/tour.py) ------------------------------------------------------


@require_safe
def tour_go(request: HttpRequest, step: str) -> HttpResponse:
    """A step's button: remember the steps that are done once opened, then go there."""
    _demo_only()
    if step not in tour_state.STEPS or step == "review":
        raise Http404
    tour = tour_state.of(request)
    home = tour.post.listing.public_id if tour.post else ""
    targets = {
        "find": "/",
        "post": "/post/phone/?as=neighbour",
        "owner": f"/demo/phone/?home={home}" if home else "/demo/phone/",
        "live": f"/homes/{home}/" if tour.done["review"] else "/",
    }
    response = redirect(targets[step])
    if step in tour_state.SEEN:
        state = tour_state.read(request)
        state["seen"] = [*state.get("seen", []), step]
        tour_state.save(response, state)
    return response


@require_POST
def tour_reset(request: HttpRequest) -> HttpResponse:
    """Start the tour again (a new home to post)."""
    _demo_only()
    return tour_state.forget(redirect("demo-try"))
