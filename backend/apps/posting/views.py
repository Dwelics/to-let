"""Post a home: the pages (ADR-0011), drawn on the server like every seeker page (ADR-0009).

    /post/                        who are you? (owner / tenant / neighbour) + your homes
    /post/phone/?as=… /post/code/?as=…   the phone code (every post has a person)
    /post/new/?as=…               the home's basics (place, size, money)
    /post/<id>/video/             the video (and the board photo): our own small script sends
                                  the files straight to our storage, like the team app
    /post/<id>/media/             (JSON) start a file · /post/<id>/media/<m>/done/ (JSON) done
    /post/<id>/finish/            shared: the owner's number · owner: what to show · Send
    /post/<id>/                   where the post stands; shared: the code and "Ask the owner"

Only the poster sees their post's pages. Pages with a phone number are never cached.
"""

from __future__ import annotations

import json
from datetime import date
from urllib.parse import quote, urlencode

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core import storage
from apps.core.icons import svg
from apps.core.words import big_money, day_month, money, t
from apps.geo.geocoding import get_geocoder
from apps.listings.models import (
    Bhk,
    Furnishing,
    HomeType,
    ListingType,
    Locality,
    PublicationState,
    TenantType,
)
from apps.media import pipeline
from apps.media.errors import MediaError
from apps.media.models import MediaKind, MediaStatus, Room
from apps.posting import hints, service
from apps.posting.models import OwnerAnswer, Post, Relation
from apps.seeker import contact, seen
from apps.seeker.phone_views import (
    Flow,
    SeeOther,
    _check_code,
    _code_page,
    _phone_page,
    _resend,
    _send_code,
)
from apps.seeker.views import _finish, _origin, choose_language, common_words, where_words

HOME_TYPES = (
    HomeType.APARTMENT,
    HomeType.HOUSE_PORTION,
    HomeType.INDEPENDENT_HOUSE,
    HomeType.VILLA,
    HomeType.PLOT,  # for sale (D-68)
)
RELATION_ICONS = {Relation.OWNER: "home", Relation.TENANT: "key", Relation.NEIGHBOUR: "signpost"}
KINDS_BY_POSTER = {MediaKind.CLIP, MediaKind.PHOTO, MediaKind.BOARD_PHOTO}


def post_csp() -> dict[str, list[str]]:
    """Like a seeker page, plus our own small script, which sends the files to our storage
    (that one other address) and shows the chosen video and photos as local blobs."""
    storage = _origin(settings.S3_PUBLIC_ENDPOINT_URL)
    ours = [storage] if storage else []
    return {
        "default-src": ["'none'"],
        "script-src": ["'self'"],
        "style-src": ["'self'"],
        "img-src": ["'self'", "blob:", *ours],
        "media-src": ["'self'", "blob:", *ours],
        "connect-src": ["'self'", *ours],
        "base-uri": ["'none'"],
        "form-action": ["'self'"],
        "frame-ancestors": ["'none'"],
    }


def _page(request, template: str, lang: str, chosen: bool, *, status=200, **context):
    words = common_words(request, lang)
    words.update(context)
    words["icons"] = {**words["icons"], **_icons()}
    response = render(request, template, words, status=status)
    response = _finish(request, response, lang, chosen, forms=True, private=True)
    response._csp_config = post_csp()
    return response


def _icons() -> dict:
    names = (
        "home",
        "key",
        "signpost",
        "videocam",
        "photo_camera",
        "my_location",
        "location_on",
        "send",
        "share",
        "chat",
        "check_circle",
        "schedule",
        "task_alt",
        "warning",
        "lock",
        "arrow_forward",
        "currency_rupee",
        "add",
        "fact_check",
        "visibility",
        "refresh",
        "radio_button_unchecked",
        "check",
        "info",
        "person",
        "family_restroom",
        "error",
        "call",
        "smartphone",
        "apartment",
        "stairs",
        "house",
        "bed",
        "weekend",
        "groups",
        "calendar_month",
        "savings",
        "photo_library",
        "wb_sunny",
        "swipe_up",
        "edit",
        "edit_location_alt",
        "bolt",
        "workspace_premium",
        "sell",
        "landscape",
        "villa",
        "forum",
    )
    return {name: svg(name) for name in names}


def _relation(request: HttpRequest) -> str:
    asked = request.GET.get("as") or request.POST.get("as")
    return asked if asked in Relation.values else Relation.OWNER


def _flow(relation: str) -> Flow:
    return Flow(
        phone_url=f"/post/phone/?as={relation}",
        code_url=f"/post/code/?as={relation}",
        back_url="/post/",
        why_key="post.phone.why",
        step=1,
        total=4,
    )


def _mine(request: HttpRequest, public_id: str) -> Post:
    user = contact.seeker_of(request)
    post = (
        Post.objects.select_related("listing__home__locality", "listing__lister", "poster")
        .filter(listing__public_id=public_id)
        .first()
    )
    if post is None or user is None or post.poster_id != user.pk:
        raise Http404
    return post


# --- /post/ ---------------------------------------------------------------------------------------


@require_GET
def start(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    user = contact.seeker_of(request)
    signed_in = user is not None
    choices = []
    for relation in Relation.values:
        href = f"/post/new/?as={relation}" if signed_in else f"/post/phone/?as={relation}"
        choices.append(
            {
                "relation": relation,
                "href": href,
                "icon": svg(RELATION_ICONS[relation]),
                "title": t(f"post.as.{relation}", lang),
                "words": t(f"post.as.{relation}.words", lang),
            }
        )
    posts = (
        list(Post.objects.filter(poster=user).select_related("listing__home")[:20]) if user else []
    )
    return _page(
        request,
        "posting/start.html",
        lang,
        chosen,
        title=t("post.start.title", lang),
        lead=t("post.start.lead", lang),
        guide=t("post.guide.start", lang),
        choices=choices,
        real_title=t("post.start.real_title", lang),
        real_words=[t(f"post.start.real.{n}", lang) for n in (1, 2, 3)],
        mine_title=t("post.mine.title", lang),
        mine=[_row(post, lang) for post in posts],
        extra=service.extra_numbers(user) if user else 0,
        extra_words=t("post.mine.extra", lang, n=service.extra_numbers(user)) if user else "",
    )


def _row(post: Post, lang: str) -> dict:
    listing = post.listing
    stage = stage_of(post)
    return {
        "href": f"/post/{listing.public_id}/",
        "what": t(
            "post.mine.what",
            lang,
            bhk=t(f"choice.bhk.{listing.home.bhk}", lang),
            area=listing.home.locality.name,
        ),
        "stage": stage,
        "stage_words": t(f"post.stage.{stage}", lang),
    }


def _views_words(listing, lang: str) -> str:
    n = seen.views_of([listing.pk]).get(listing.pk, 0)
    return seen.views_words(n, lang) if n else ""


def stage_of(post: Post) -> str:
    """One word for where a post stands (post.stage.<word>)."""
    listing = post.listing
    state = listing.publication_state
    if state == PublicationState.PUBLISHED:
        return "shown"
    if state in (PublicationState.REMOVED, PublicationState.REJECTED):
        return {
            OwnerAnswer.NOT_FREE: "owner_not_free",
            OwnerAnswer.NOT_MINE: "owner_not_mine",
            OwnerAnswer.NO_ANSWER: "owner_no_answer",
        }.get(post.owner_answer, "closed")
    if state in (PublicationState.SUBMITTED, PublicationState.IN_REVIEW):
        return "person"
    if state == PublicationState.NEEDS_CORRECTION:
        return "fix"
    if state != PublicationState.DRAFT:
        return "closed"
    if post.sent_at is None:
        return "draft"
    if post.waiting_for_owner:
        return "owner"
    return "checking"


# --- The phone code -------------------------------------------------------------------------------


@require_http_methods(["GET", "POST"])
def phone(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    relation = _relation(request)
    flow = _flow(relation)
    if contact.seeker_of(request) is not None and "change" not in request.GET:
        return SeeOther(f"/post/new/?as={relation}")
    if request.method == "POST":
        return _send_code(request, lang, chosen, flow)
    pending = contact.pending_phone(request)
    return _phone_page(request, lang, chosen, flow, value=pending[-10:] if pending else "")


@require_http_methods(["GET", "POST"])
def code(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    relation = _relation(request)
    flow = _flow(relation)
    number = contact.pending_phone(request)
    if number is None:
        return SeeOther(flow.phone_url)
    if request.method == "GET":
        return _code_page(request, lang, chosen, flow, number)
    if request.POST.get("action") == "resend":
        return _resend(request, lang, chosen, flow, number)
    outcome = _check_code(request, lang, chosen, flow, number)
    if isinstance(outcome, HttpResponse):
        return outcome
    return SeeOther(f"/post/new/?as={relation}")


# --- /post/new/: the basics -----------------------------------------------------------------------


def _int(raw: str) -> int | None:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())[:9]
    return int(digits) if digits else None


def _float(raw: str) -> float | None:
    try:
        value = float(raw)
    except TypeError, ValueError:
        return None
    return value if -180 <= value <= 180 else None


def _date(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _basics(request: HttpRequest, relation: str) -> service.Basics:
    data = request.POST
    free = data.get("free", "now")
    home_type = data.get("home_type", "")
    # A plot has no rooms (D-68): the page hides the size question for it.
    bhk = Bhk.NONE if home_type == HomeType.PLOT else data.get("bhk", "")
    return service.Basics(
        relation=relation,
        home_type=home_type,
        bhk=bhk,
        listing_type=data.get("listing_type", ListingType.RENT),
        amount=_int(data.get("amount", "")) or 0,
        deposit=_int(data.get("deposit", "")),
        maintenance=_int(data.get("maintenance", "")),
        furnishing=data.get("furnishing", ""),
        tenant_types=tuple(data.getlist("tenant_types"))[:3],
        available_from=_date(data.get("free_from", "")) if free == "later" else None,
        lat=_float(data.get("lat", "")),
        lng=_float(data.get("lng", "")),
        area=data.get("area", "")[:80] or _typed_area(data.get("where", "")),
        address=" ".join(data.get("address", "").split())[: service.MAX_ADDRESS + 1],
        pincode="".join(ch for ch in data.get("pincode", "") if ch.isdigit())[:7],
    )


def _typed_area(typed: str) -> str:
    """Typed with no script (or not picked from the list): the best area for the words, or
    the first area of a PIN code (D-68)."""
    found = get_geocoder().search(typed[:60], limit=1) if typed.strip() else []
    return found[0].slug if found else ""


# Demo mode (ADR-0011 §4): a sample home, filled in for the visitor on a laptop.
SAMPLE_AREA = "hsr-layout-sector-6"
SAMPLE_HOME = {
    "home_type": "apartment",
    "bhk": "2bhk",
    "listing_type": "rent",
    "amount": "26000",
    "deposit": "100000",
    "furnishing": "semi",
    "free": "now",
}


def _sample_form() -> QueryDict:
    areas = Locality.objects.filter(is_active=True)
    area = areas.filter(slug=SAMPLE_AREA).first() or areas.order_by("name").first()
    form = QueryDict(mutable=True)
    for name, value in {**SAMPLE_HOME, "area": area.slug if area else ""}.items():
        form[name] = value
    form.setlist("tenant_types", ["family"])
    return form


# The basics' screens, in order (new.html's data-slide): where, what, the money, the deposit,
# who, when.
SLIDES = ("place", "home", "money", "deposit", "who", "free")


def _choices(prefix: str, values, lang: str, chosen) -> list[dict]:
    picked = chosen if isinstance(chosen, (list, tuple, set)) else [chosen]
    return [{"value": v, "words": t(f"{prefix}.{v}", lang), "on": v in picked} for v in values]


@require_http_methods(["GET", "POST"])
def new(request: HttpRequest) -> HttpResponse:
    lang, chosen = choose_language(request)
    relation = _relation(request)
    user = contact.seeker_of(request)
    if user is None:
        return SeeOther(f"/post/phone/?as={relation}")
    problem = service.why_not(user)
    if problem and problem != "sign_in":
        return _cant(request, lang, chosen, problem)
    errors: dict[str, str] = {}
    form = request.POST if request.method == "POST" else {}
    sample = settings.DEMO_MODE and request.method == "GET" and request.GET.get("sample") == "1"
    if sample:
        form = _sample_form()
    if request.method == "POST":
        basics = _basics(request, relation)
        errors = service.check_basics(basics)
        if not errors:
            try:
                post = service.start(user, basics)
            except service.PostError as error:
                errors = {"place" if error.code == "out_of_area" else "form": error.code}
            else:
                return SeeOther(f"/post/{post.listing.public_id}/video/")
    return _basics_page(
        request, lang, chosen, relation=relation, form=form, errors=errors, sample=sample
    )


@require_http_methods(["GET", "POST"])
def edit(request: HttpRequest, public_id: str) -> HttpResponse:
    """The review's "Change" (D-68): the same questions, answered already, before Send."""
    lang, chosen = choose_language(request)
    post = _mine(request, public_id)
    if post.sent_at is not None:
        return SeeOther(f"/post/{public_id}/")
    errors: dict[str, str] = {}
    if request.method == "POST":
        basics = _basics(request, post.relation)
        errors = service.check_basics(basics)
        if not errors:
            try:
                service.update_basics(post, basics)
            except service.PostError as error:
                errors = {"place" if error.code == "out_of_area" else "form": error.code}
            else:
                return SeeOther(f"/post/{public_id}/finish/")
        form = request.POST
    else:
        form = _form_of(post)
    return _basics_page(
        request, lang, chosen, relation=post.relation, form=form, errors=errors, post=post
    )


def _form_of(post: Post) -> QueryDict:
    """A sent-back form of what the post holds now (for the questions, answered)."""
    listing, home = post.listing, post.listing.home
    form = QueryDict(mutable=True)
    amount = {
        ListingType.LEASE: listing.lease_amount,
        ListingType.SALE: listing.sale_amount,
    }.get(listing.listing_type, listing.rent_amount)
    values = {
        "home_type": home.home_type,
        "bhk": home.bhk,
        "listing_type": listing.listing_type,
        "amount": str(amount or ""),
        "deposit": str(listing.deposit_amount or ""),
        "maintenance": str(listing.maintenance_amount or ""),
        "furnishing": listing.furnishing,
        "free": "later" if listing.available_from else "now",
        "free_from": listing.available_from.isoformat() if listing.available_from else "",
        "area": home.locality.slug,
        "where": home.locality.name,
        "address": home.address or "",
        "pincode": home.pincode,
    }
    if post.place_by_phone and home.location is not None:
        values["lat"] = f"{home.location.y:.6f}"
        values["lng"] = f"{home.location.x:.6f}"
    for name, value in values.items():
        form[name] = value
    form.setlist("tenant_types", list(listing.tenant_types or []))
    return form


def _basics_page(request, lang, chosen, *, relation, form, errors, sample=False, post=None):
    get = form.get if form else (lambda name, default="": default)
    lease = get("listing_type", ListingType.RENT) == ListingType.LEASE
    area_slug = get("area", "")
    area = Locality.objects.filter(slug=area_slug).first() if area_slug else None
    found = ""
    if area is not None:
        found = f"✓ {area.label(lang)}" + (f" · {area.pincode}" if area.pincode else "")
    at = request.GET.get("at", "")
    return _page(
        request,
        "posting/new.html",
        lang,
        chosen,
        status=400 if errors else 200,
        relation=relation,
        post=post,
        form_action=f"/post/{post.listing.public_id}/edit/" if post else request.get_full_path(),
        start_at=SLIDES.index(at) if at in SLIDES else 0,
        steps={"n": 2, "total": 4, "words": t("common.step", lang, n=2, total=4)},
        title=t(f"post.new.title.{relation}", lang),
        lead=t(f"post.new.lead.{relation}", lang),
        errors={key: t(f"post.error.{code}", lang) for key, code in errors.items()},
        place={"title": t("post.new.place", lang), "why": t("post.new.place.why", lang)},
        where=where_words(
            lang,
            use_phone=t("post.new.place.use_phone", lang),
            label=t("post.new.place.or_area", lang),
            denied=t("post.new.place.denied", lang),
            text=get("where", "") or (area.label(lang) if area else ""),
            area=area_slug,
            lat=get("lat", ""),
            lng=get("lng", ""),
            status=found,
            status_ok=bool(found),
        ),
        address={
            "label": t("post.new.address", lang),
            "value": get("address", ""),
            "why": t("post.new.address.why", lang),
            "max": service.MAX_ADDRESS,
        },
        pincode={
            "label": t("post.new.pincode", lang),
            "value": get("pincode", "") or (area.pincode if area else ""),
        },
        home_types=_choices("choice.home_type", HOME_TYPES, lang, get("home_type", "")),
        home_type_title=t("post.new.home_type", lang),
        bhks=_choices("choice.bhk", Bhk.values, lang, get("bhk", "")),
        bhk_title=t("post.new.bhk", lang),
        types=[
            # The owner sells (D-68): "Sell", where a seeker reads "Sale".
            {**c, "words": t("post.type.sale", lang)} if c["value"] == ListingType.SALE else c
            for c in _choices(
                "choice.listing_type",
                ListingType.values,
                lang,
                get("listing_type", ListingType.RENT),
            )
        ],
        type_title=t("post.new.type", lang),
        lease=lease,
        amount={
            "rent": t("post.new.rent", lang),
            "lease": t("post.new.lease", lang),
            "sale": t("post.new.sale", lang),
            "value": get("amount", ""),
        },
        deposit={"words": t("post.new.deposit", lang), "value": get("deposit", "")},
        maintenance={"words": t("post.new.maintenance", lang), "value": get("maintenance", "")},
        optional=t("post.new.optional", lang),
        furnishings=_choices("choice.furnishing", Furnishing.values, lang, get("furnishing", "")),
        furnishing_title=t("post.new.furnishing", lang),
        tenants=_choices(
            "choice.tenant_type",
            TenantType.values,
            lang,
            form.getlist("tenant_types") if form else [],
        ),
        tenants_title=t("post.new.tenants", lang),
        free={
            "title": t("post.new.free", lang),
            "now": t("post.new.free.now", lang),
            "later": t("post.new.free.later", lang),
            "picked": get("free", "now"),
            "date": get("free_from", ""),
            "min": timezone.localdate().isoformat(),
        },
        next_words=t("post.edit.save", lang) if post else t("post.new.next", lang),
        back_words=t("common.back", lang),
        back_href=f"/post/{post.listing.public_id}/finish/" if post else "/post/",
        # One question a screen (D-67): the guide's words for each, and the amounts to tap.
        guide={
            "first": t(f"post.guide.{SLIDES[0]}", lang),
            "lines": json.dumps({key: t(f"post.guide.{key}", lang) for key in SLIDES}),
        },
        usual_words=t("post.new.usual", lang),
        hints_json=json.dumps(hints.hints()),
        money_json=json.dumps(
            {
                "money": t("fmt.money", lang),
                "lakh": t("fmt.lakh", lang),
                "crore": t("fmt.crore", lang),
                "months": t("fmt.months", lang),
            }
        ),
        demo_fill=(
            {"href": f"/post/new/?as={relation}&sample=1", "words": t("post.demo.fill", lang)}
            if settings.DEMO_MODE and not sample and request.method == "GET" and post is None
            else None
        ),
        demo_filled=t("post.demo.filled", lang) if sample else "",
    )


def _cant(request, lang, chosen, problem: str) -> HttpResponse:
    return _page(
        request,
        "posting/cant.html",
        lang,
        chosen,
        status=403,
        title=t("post.cant.title", lang),
        words=t(f"post.error.{problem}", lang),
        back_words=t("common.back", lang),
    )


# --- /post/<id>/video/ ----------------------------------------------------------------------------


def _media_rows(post: Post) -> list[dict]:
    rows = []
    for media in post.listing.media.exclude(status=MediaStatus.FAILED).order_by("position", "pk"):
        rows.append({"id": media.public_id, "kind": media.kind, "status": media.status})
    return rows


@require_GET
def video(request: HttpRequest, public_id: str) -> HttpResponse:
    lang, chosen = choose_language(request)
    post = _mine(request, public_id)
    if post.sent_at is not None:
        return SeeOther(f"/post/{public_id}/")
    rows = _media_rows(post)
    words = {
        key: t(f"post.video.{key}", lang)
        for key in (
            "record",
            "again",
            "photos",
            "board",
            "sending",
            "sent",
            "short",
            "big",
            "failed",
            "retry",
            "tips_title",
            "tip1",
            "tip2",
            "tip3",
            "board_title",
            "board_words",
            "photos_title",
            "photos_words",
            "ready",
        )
    }
    return _page(
        request,
        "posting/video.html",
        lang,
        chosen,
        post=post,
        public_id=public_id,
        steps={"n": 3, "total": 4, "words": t("common.step", lang, n=3, total=4)},
        title=t("post.video.title", lang),
        lead=t("post.video.lead", lang),
        guide=t("post.guide.video", lang),
        words=words,
        words_json=json.dumps(words),
        has_video=any(r["kind"] == MediaKind.CLIP for r in rows),
        photo_count=sum(1 for r in rows if r["kind"] == MediaKind.PHOTO),
        has_board=any(r["kind"] == MediaKind.BOARD_PHOTO for r in rows),
        board_needed=post.relation == Relation.NEIGHBOUR,
        demo=_demo_media(post, rows, lang),
        next_href=f"/post/{public_id}/finish/",
        next_words=t("post.new.next", lang),
        back_words=t("common.back", lang),
    )


def _demo_media(post: Post, rows: list[dict], lang: str) -> dict | None:
    """Demo mode: the buttons that add a sample video and board photo (none to film here)."""
    if not settings.DEMO_MODE:
        return None
    kinds = {r["kind"] for r in rows}
    return {
        "video": MediaKind.CLIP not in kinds,
        "board": post.relation == Relation.NEIGHBOUR and MediaKind.BOARD_PHOTO not in kinds,
        "video_words": t("post.demo.video", lang),
        "board_words": t("post.demo.board", lang),
        "wait_words": t("post.demo.wait", lang),
    }


@require_POST
def sample(request: HttpRequest, public_id: str) -> HttpResponse:
    """Demo mode: add the sample walkthrough or the sample To-Let board, through the same
    pipeline as a filmed one (the poster's own upload). 404 outside demo mode."""
    if not settings.DEMO_MODE:
        raise Http404
    from apps.demo import samples, tour  # the demo app, only in demo mode

    post = _mine(request, public_id)
    kind = request.POST.get("kind", "")
    if post.sent_at is not None or kind not in (MediaKind.CLIP, MediaKind.BOARD_PHOTO):
        raise Http404
    if kind == MediaKind.BOARD_PHOTO and post.relation != Relation.NEIGHBOUR:
        raise Http404
    if post.listing.media.filter(kind=kind).exclude(status=MediaStatus.FAILED).exists():
        return SeeOther(f"/post/{public_id}/video/")  # one is there already (a double tap)
    if kind == MediaKind.CLIP:
        data, content_type, room = samples.walkthrough(), "video/mp4", Room.OTHER
    else:
        number = tour.owner_number(post)
        data, content_type, room = samples.board(number, seed=post.pk), "image/jpeg", ""
    media, _ticket = pipeline.start_upload(
        post.listing,
        by=post.poster,
        kind=kind,
        content_type=content_type,
        size_bytes=len(data),
        room=room,
    )
    storage.upload(media.original_key, data, content_type=content_type)
    media = pipeline.finish_upload(media, by=post.poster)
    if media.status == MediaStatus.UPLOADED:
        pipeline.process(media)  # a video: ready now, so the tour need not wait for the job
    return SeeOther(f"/post/{public_id}/video/")


@require_POST
def media_start(request: HttpRequest, public_id: str) -> JsonResponse:
    """Start one file: returns where to PUT it (our storage, a short-lived signed address)."""
    post = _mine(request, public_id)
    try:
        body = json.loads(request.body or b"{}")
        kind = str(body.get("kind", ""))
        content_type = str(body.get("content_type", "")).split(";")[0].strip().lower()
        size = int(body.get("size", 0))
    except ValueError, TypeError:
        return JsonResponse({"error": "bad_request"}, status=400)
    if kind not in KINDS_BY_POSTER or post.sent_at is not None:
        return JsonResponse({"error": "not_allowed"}, status=403)
    if kind == MediaKind.BOARD_PHOTO and post.relation != Relation.NEIGHBOUR:
        return JsonResponse({"error": "not_allowed"}, status=403)
    room = "" if kind == MediaKind.BOARD_PHOTO else Room.OTHER
    try:
        media, ticket = pipeline.start_upload(
            post.listing,
            by=post.poster,
            kind=kind,
            content_type=content_type,
            size_bytes=size,
            room=room,
        )
    except MediaError as error:
        return JsonResponse({"error": error.code}, status=error.status)
    return JsonResponse(
        {
            "id": media.public_id,
            "url": ticket.url,
            "method": ticket.method,
            "headers": ticket.headers,
        },
        status=201,
    )


@require_POST
def media_done(request: HttpRequest, public_id: str, media_id: str) -> JsonResponse:
    post = _mine(request, public_id)
    media = post.listing.media.filter(public_id=media_id).first()
    if media is None:
        raise Http404
    try:
        media = pipeline.finish_upload(media, by=post.poster)
    except MediaError as error:
        return JsonResponse({"error": error.code}, status=error.status)
    return JsonResponse({"id": media.public_id, "status": media.status})


# --- /post/<id>/finish/ ---------------------------------------------------------------------------


@require_http_methods(["GET", "POST"])
def finish(request: HttpRequest, public_id: str) -> HttpResponse:
    lang, chosen = choose_language(request)
    post = _mine(request, public_id)
    if post.sent_at is not None:
        return SeeOther(f"/post/{public_id}/")
    error = ""
    value = ""
    demo_number = ""
    if settings.DEMO_MODE and post.shared:
        from apps.demo import tour  # the demo app, only in demo mode

        demo_number = tour.owner_number(post)
        value = demo_number
    if request.method == "POST":
        value = request.POST.get("owner_phone", "")[:20]
        try:
            if post.shared:
                service.set_owner_number(post, value, name=request.POST.get("owner_name", ""))
            service.send(
                post,
                show_number=request.POST.get("show_number") == "yes" or post.shared,
                whatsapp_chat=request.POST.get("whatsapp_chat") == "yes",
                weekly=request.POST.get("weekly") == "yes" or post.shared,
                # The page answers at once; the photos and the checks run in a job (D-68).
                advance_now=False,
            )
        except service.PostError as problem:
            error = t(f"post.error.{problem.code}", lang)
        else:
            sent = SeeOther(f"/post/{public_id}/")
            if settings.DEMO_MODE:
                from apps.demo import tour  # the demo app, only in demo mode

                return tour.note_post(request, sent, public_id)  # the tour's own home
            return sent
    missing = service.what_is_missing(post)
    missing = [m for m in missing if m != "owner_number"]
    return _page(
        request,
        "posting/finish.html",
        lang,
        chosen,
        review=_review(post, lang),
        review_title=t("post.review.title", lang),
        change_words=t("common.change", lang),
        status=400 if error else 200,
        post=post,
        public_id=public_id,
        steps={"n": 4, "total": 4, "words": t("common.step", lang, n=4, total=4)},
        title=t("post.finish.title.shared" if post.shared else "post.finish.title.owner", lang),
        guide=t("post.guide.finish.shared" if post.shared else "post.guide.finish.owner", lang),
        error=error,
        missing=[{"words": t(f"post.missing.{m}", lang)} for m in missing],
        fix_href=f"/post/{public_id}/video/",
        fix_words=t("post.finish.fix", lang),
        owner_phone={
            "label": t("post.finish.owner_phone", lang),
            "value": value,
            "why": t("post.finish.owner_phone.why", lang),
            "demo": t("post.demo.owner", lang) if demo_number and value == demo_number else "",
        },
        owner_name=t("post.finish.owner_name", lang),
        optional=t("post.new.optional", lang),
        show_number=t("post.finish.show_number", lang),
        whatsapp_chat=t("post.finish.whatsapp_chat", lang),
        weekly=t("post.finish.weekly", lang),
        weekly_why=t("post.finish.weekly.why", lang),
        promise=t(
            "post.finish.promise.shared" if post.shared else "post.finish.promise.owner", lang
        ),
        send_words=t("post.finish.send", lang),
        back_href=f"/post/{public_id}/video/",
        back_words=t("common.back", lang),
    )


@require_GET
def premium(request: HttpRequest) -> HttpResponse:
    """Premium (D-68): what it gives, its price, and one button that asks our team on WhatsApp.
    Staff turn it on after the payment (the back office's "Premium for 7 days")."""
    lang, chosen = choose_language(request)
    user = contact.seeker_of(request)
    public_id = request.GET.get("home", "")[:12]
    post = (
        Post.objects.filter(listing__public_id=public_id, poster=user)
        .select_related("listing__home__locality")
        .first()
        if user is not None and public_id
        else None
    )
    listing = post.listing if post else None
    site = request.build_absolute_uri("/").rstrip("/")
    text = t(
        "premium.ask_text",
        lang,
        link=f"{site}/homes/{listing.public_id}/" if listing else site,
    )
    digits = "".join(
        ch for ch in (settings.WHATSAPP_PUBLIC_NUMBER or settings.SEEKER_HELP_PHONE) if ch.isdigit()
    )
    price = settings.PREMIUM_PRICE_RUPEES
    return _page(
        request,
        "posting/premium.html",
        lang,
        chosen,
        title=t("premium.title", lang),
        lead=t("premium.lead", lang),
        perks=[
            {
                "svg": svg("bolt"),
                "words": t("premium.perk.first", lang, days=settings.PREMIUM_DAYS),
            },
            {"svg": svg("workspace_premium"), "words": t("premium.perk.tag", lang)},
            {"svg": svg("visibility"), "words": t("premium.perk.views", lang)},
        ],
        price=(
            t("premium.price", lang, amount=money(price, lang), days=settings.PREMIUM_DAYS)
            if price
            else t("premium.price_ask", lang)
        ),
        home=(
            t(
                "post.mine.what",
                lang,
                bhk=t(f"choice.bhk.{listing.home.bhk}", lang),
                area=listing.home.locality.name,
            )
            if listing
            else ""
        ),
        views=_views_words(listing, lang) if listing else "",
        featured=t("premium.on", lang) if listing and listing.is_featured() else "",
        ask_href=f"https://wa.me/{digits}?{urlencode({'text': text}, quote_via=quote)}"
        if digits
        else "#help",
        ask_words=t("premium.ask", lang),
        how=t("premium.how", lang),
        honest=t("premium.honest", lang),
        back_href=f"/post/{listing.public_id}/" if listing else "/post/",
        back_words=t("common.back", lang),
    )


def _review(post: Post, lang: str) -> list[dict]:
    """Everything the poster said, one row each, with a way back to change it (D-68): the last
    look before Send."""
    listing, home = post.listing, post.listing.home
    edit = f"/post/{listing.public_id}/edit/?at="
    lease = listing.listing_type == ListingType.LEASE
    pin = home.pincode or home.locality.pincode
    place = home.locality.label(lang) + (f" · {pin}" if pin else "")
    if home.address:
        place += f" · {home.address}"
    if listing.listing_type == ListingType.SALE:
        money_words = t("post.review.sale", lang, amount=big_money(listing.sale_amount or 0, lang))
    else:
        amount = listing.lease_amount if lease else listing.rent_amount
        money_words = t(
            "post.review.lease" if lease else "post.review.rent",
            lang,
            amount=money(amount or 0, lang),
        )
    costs = []
    if not lease and listing.deposit_amount:
        costs.append(t("post.review.deposit", lang, amount=money(listing.deposit_amount, lang)))
    if listing.maintenance_amount:
        costs.append(
            t("post.review.maintenance", lang, amount=money(listing.maintenance_amount, lang))
        )
    who = [t(f"choice.tenant_type.{v}", lang) for v in listing.tenant_types or []]
    if listing.furnishing:
        who.insert(0, t(f"choice.furnishing.{listing.furnishing}", lang))
    free = (
        t("post.review.free_from", lang, day=day_month(listing.available_from, lang))
        if listing.available_from
        else t("post.review.free_now", lang)
    )
    media = listing.media.exclude(status=MediaStatus.FAILED)
    clips = media.filter(kind=MediaKind.CLIP).count()
    photos = media.filter(kind=MediaKind.PHOTO).count()
    rows = [
        ("location_on", t("post.review.place", lang), place, f"{edit}place"),
        (
            "house",
            t("post.review.home", lang),
            " · ".join(
                (t(f"choice.home_type.{home.home_type}", lang), t(f"choice.bhk.{home.bhk}", lang))
            ),
            f"{edit}home",
        ),
        ("currency_rupee", t("post.review.money", lang), money_words, f"{edit}money"),
        ("savings", t("post.review.costs", lang), " · ".join(costs) or "—", f"{edit}deposit"),
        ("groups", t("post.review.who", lang), " · ".join(who) or "—", f"{edit}who"),
        ("calendar_month", t("post.review.free", lang), free, f"{edit}free"),
        (
            "videocam",
            t("post.review.media", lang),
            # Before Send the photos are not cut yet: say so, not "0 photos" (D-68).
            t("post.review.media_count", lang, clips=clips, photos=photos)
            if photos or not clips
            else t("post.review.media_video", lang, clips=clips),
            f"/post/{listing.public_id}/video/",
        ),
    ]
    return [
        {"svg": svg(icon), "label": label, "value": value, "href": href}
        for icon, label, value, href in rows
    ]


# --- /post/<id>/ ----------------------------------------------------------------------------------


@require_GET
def status(request: HttpRequest, public_id: str) -> HttpResponse:
    lang, chosen = choose_language(request)
    post = _mine(request, public_id)
    if post.sent_at is None:
        return SeeOther(f"/post/{public_id}/video/")
    stage = stage_of(post)
    listing = post.listing
    our_number = settings.WHATSAPP_PUBLIC_NUMBER.lstrip("+")
    share = ""
    if post.waiting_for_owner and listing.lister is not None:
        text = service.share_text(post, lang, our_number)
        owner_digits = listing.lister.phone.lstrip("+")
        share = f"https://wa.me/{owner_digits}?text={quote(text)}"
    order = ["sent", "owner", "checking", "shown"] if post.shared else ["sent", "checking", "shown"]
    reached = {
        "draft": 0,
        "owner": 1,
        "checking": 2 if post.shared else 1,
        "person": 2 if post.shared else 1,
        "shown": len(order),
    }.get(stage, 1)
    steps = [
        {"words": t(f"post.status.step.{name}", lang), "done": i < reached, "now": i == reached}
        for i, name in enumerate(order)
    ]
    waiting = stage in ("owner", "checking")
    return _page(
        request,
        "posting/status.html",
        lang,
        chosen,
        post=post,
        stage=stage,
        # The guide cheers once the post is on its way, and the page throws confetti when it
        # is live (D-67).
        guide=t("post.guide.shown" if stage == "shown" else "post.guide.sent", lang)
        if stage in ("owner", "checking", "person", "shown")
        else "",
        title=t(f"post.stage.{stage}", lang),
        words=t(f"post.status.{stage}", lang, extra=service.REWARD_NUMBERS),
        steps=steps,
        code=post.code if post.waiting_for_owner else "",
        code_words=t("post.status.code", lang, code=post.code or ""),
        share_href=share,
        share_words=t("post.status.share", lang),
        demo_phone=settings.DEMO_MODE and post.waiting_for_owner,
        demo_phone_words=t("post.status.demo_phone", lang),
        home_href=f"/homes/{listing.public_id}/" if stage == "shown" else "",
        home_words=t("post.status.see_home", lang),
        # Shown (D-68): how many saw it, and Premium for more.
        views=_views_words(listing, lang) if stage == "shown" else "",
        views_none=t("seen.none", lang),
        premium_href=f"/premium/?home={listing.public_id}" if stage == "shown" else "",
        premium_words=t("premium.more", lang),
        featured=t("premium.on", lang) if listing.is_featured() else "",
        refresh=waiting,
        # Checking takes seconds (D-68): look again every 3 s; the owner's answer, every 20 s.
        refresh_seconds=3 if stage == "checking" else 20,
        refresh_words=t("post.status.refresh", lang),
        mine_href="/post/",
        mine_words=t("post.mine.title", lang),
        money=money(listing.rent_amount or listing.lease_amount or 0, lang),
        what=t(
            "post.mine.what",
            lang,
            bhk=t(f"choice.bhk.{listing.home.bhk}", lang),
            area=listing.home.locality.name,
        ),
        sent_on=day_month(timezone.localtime(post.sent_at).date(), lang),
    )
