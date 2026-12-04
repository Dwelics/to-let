"""/demo/, "Try To-Let": everyone who uses To-Let on one page, with one-tap sign-in for the
team's screens (ADR-0010 D-55). Only while demo mode is on; otherwise these addresses don't
exist (404). No passwords: the demo's staff accounts have none (apps/demo/staff.py).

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
from apps.core.words import t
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
    words.update(
        title=t("demo.title", lang),
        lead=t("demo.lead", lang),
        homes=t("demo.homes", lang, n=count) if count else t("demo.homes_none", lang),
        how=t("demo.how", lang),
        seeker={
            "title": t("demo.seeker.title", lang),
            "body": t("demo.seeker.body", lang),
            "go": t("demo.seeker.go", lang),
            "href": "/",
        },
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
    return redirect(screen_of(role))
