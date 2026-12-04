"""Try To-Let's guided tour (demo mode only, ADR-0011 §4): the whole story in five steps, with
the visitor's own home moving through it.

  1 find    Watch homes, open one, see the owner's number with the phone code (on screen).
  2 post    Post a home a neighbour saw: a sample home, a sample video and board photo, the
            number on the board.
  3 owner   The owner says yes on the demo's owner's phone.
  4 review  Our team checks it (or the checks found nothing unusual and it is shown already).
  5 live    The home on To-Let.

Where the visitor is lives in a signed cookie, not the session: the one-tap sign-in as the
reviewer and the phone code each start a new session, and the tour must survive both. The
cookie holds only the post's public id and the steps the visitor opened: nothing personal.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from django.conf import settings
from django.http import HttpRequest, HttpResponse

from apps.listings.models import PublicationState
from apps.posting.models import OwnerAnswer, Post

COOKIE = "tolet_demo_tour"
SALT = "apps.demo.tour"
MAX_AGE = 7 * 24 * 3600
STEPS = ("find", "post", "owner", "review", "live")
SEEN = ("find", "live")  # the steps that are done once opened; the others follow the home
PUBLIC_ID = re.compile(r"^[a-z0-9]{6,20}$")


@dataclass(frozen=True)
class Tour:
    post: Post | None
    seen: frozenset[str]

    @property
    def done(self) -> dict[str, bool]:
        post = self.post
        sent = post is not None and post.sent_at is not None
        said_yes = sent and post.owner_answer == OwnerAnswer.YES
        shown = said_yes and post.listing.publication_state == PublicationState.PUBLISHED
        return {
            "find": "find" in self.seen,
            "post": sent,
            "owner": said_yes,
            "review": shown,
            "live": shown and "live" in self.seen,
        }

    @property
    def said_no(self) -> bool:
        """The owner turned it down (not free, not their home): the home is not shown."""
        post = self.post
        return post is not None and post.owner_answer not in ("", OwnerAnswer.YES)

    @property
    def current(self) -> str | None:
        """The step to do now: the first one not done (None: all done)."""
        done = self.done
        if self.said_no:
            return "post"  # post another home
        return next((step for step in STEPS if not done[step]), None)

    @property
    def started(self) -> bool:
        return bool(self.seen) or self.post is not None

    @property
    def shown_by_a_person(self) -> bool:
        """The checks asked for a person before the home was shown (step 4 had work)."""
        return bool(self.post and self.post.problems)


def read(request: HttpRequest) -> dict:
    """The cookie's state, or {} (none, forged, or from an older shape)."""
    raw = request.get_signed_cookie(COOKIE, default=None, salt=SALT, max_age=MAX_AGE)
    if not raw:
        return {}
    try:
        state = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(state, dict):
        return {}
    post = state.get("post")
    seen = state.get("seen")
    return {
        "post": post if isinstance(post, str) and PUBLIC_ID.match(post) else "",
        "seen": sorted({s for s in seen if s in SEEN}) if isinstance(seen, list) else [],
    }


def save(response: HttpResponse, state: dict) -> HttpResponse:
    response.set_signed_cookie(
        COOKIE,
        json.dumps({"post": state.get("post", ""), "seen": sorted(set(state.get("seen", [])))}),
        salt=SALT,
        max_age=MAX_AGE,
        httponly=True,
        samesite="Lax",
        secure=settings.SESSION_COOKIE_SECURE,
    )
    return response


def forget(response: HttpResponse) -> HttpResponse:
    response.delete_cookie(COOKIE, samesite="Lax")
    return response


def of(request: HttpRequest) -> Tour:
    state = read(request)
    post = None
    if state.get("post"):
        post = (
            Post.objects.select_related("listing__home__locality")
            .filter(listing__public_id=state["post"])
            .first()
        )
    return Tour(post=post, seen=frozenset(state.get("seen", [])))


def note_post(request: HttpRequest, response: HttpResponse, public_id: str) -> HttpResponse:
    """The visitor sent a post: it is the tour's home from now on (demo mode only)."""
    if not settings.DEMO_MODE:
        return response
    state = read(request)
    state["post"] = public_id
    return save(response, state)


def owner_number(post: Post) -> str:
    """The made-up number on a tour home's sample board, and so the owner's (10 digits; the
    demo's other made-up numbers are +91 80000000NN and 80000001NN, never these)."""
    return f"80009{post.pk % 100000:05d}"
