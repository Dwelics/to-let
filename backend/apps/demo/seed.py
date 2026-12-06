"""The demo homes (ADR-0010 D-57): about a dozen sample homes across HSR Layout's sectors, made
through the same steps a real home goes through, so every screen shows them the way it would
show a real one:

  the field team records it (a home, its owner, the owner's permissions, the board photo and
  the room photos through the media pipeline) -> the owner's "still free" -> sent to review ->
  the reviewer opens it and shows it to seekers.

The last two stop at "sent to review", so the demo's reviewer has homes to check (one of them a
broker's, with the fee the review screen puts first).

Then three homes are posted on the website through the real posting steps (ADR-0011): one by
its owner, one shared by a tenant whose owner said yes on the demo's owner's phone, and one
shared by a neighbour that still waits for the owner's yes, so /demo/phone/ has a chat to
answer from the first minute.

Everything is marked: `source = demo` (shown only in demo mode), owners called "Demo owner N",
made-up numbers (+91 80000000NN: no Bengaluru subscriber number starts with 0, and the demo
never calls), drawn pictures with a DEMO badge. The walkthrough clips are drawn by a background
job (they take ~20 s each), unless asked for now.
"""

from __future__ import annotations

import random
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from io import BytesIO
from pathlib import Path

from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core import storage
from apps.demo.render import HomeSpec, make_clip, render_home
from apps.demo.render.rooms import board_picture
from apps.demo.staff import demo_staff
from apps.listings import lifecycle
from apps.listings.models import (
    CLOSED_PUBLICATION_STATES,
    AvailabilityState,
    ConfirmationSource,
    Home,
    Lister,
    Listing,
    ListingViewDay,
    Locality,
    PublicationState,
    Source,
    StateReason,
)
from apps.media import pipeline
from apps.media.models import ListingMedia, MediaKind, MediaStatus
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

# A drawn picture's kind -> the room our team files it under (apps/media Room).
ROOMS = {
    "living": "hall",
    "building": "exterior",
    "kitchen": "kitchen",
    "bedroom": "bedroom",
    "bathroom": "bathroom",
    "balcony": "balcony",
}
NOTICE = "demo"  # the consent records' notice version: these owners are made up


@dataclass(frozen=True)
class DemoHome:
    bhk: str
    home_type: str
    furnishing: str
    lister_role: str = "owner"
    rent: int | None = None
    lease: int | None = None
    deposit: int | None = None
    maintenance: int | None = None
    broker_fee: int | None = None
    tenants: tuple[str, ...] = ("family",)
    floor: int = 1
    free_in_days: int = 0  # 0 = free now
    answered_hours: int = 30  # when the owner last said it is free
    water: tuple[str, ...] = ("municipal",)
    car: bool = False
    veg_only: bool = False
    pets: bool | None = None
    extras: dict = field(default_factory=dict)
    to_review: bool = False  # sent to the reviewer, not shown yet (the demo's review queue)
    sale: int | None = None  # a price: the home is for sale (D-68)
    area: str = ""  # an area's slug (Bengaluru's areas, D-68); "" = HSR Layout's sectors in turn


# Realistic HSR Layout homes (rents and deposits of 2025-26 listings, rounded) [E].
HOMES = (
    DemoHome("2bhk", "apartment", "semi", rent=28000, deposit=150000, maintenance=2500,
             tenants=("family", "bachelor_women"), floor=2, answered_hours=20),
    DemoHome("1bhk", "house_portion", "unfurnished", rent=16500, deposit=80000, maintenance=0,
             tenants=("bachelor_men", "bachelor_women"), floor=2, free_in_days=10,
             answered_hours=70, water=("municipal", "borewell")),
    DemoHome("3bhk", "apartment", "full", lister_role="broker", rent=52000, deposit=300000,
             maintenance=4500, broker_fee=52000, floor=4, answered_hours=40, car=True),
    DemoHome("2bhk", "independent_house", "semi", lease=1200000, floor=0, free_in_days=20,
             answered_hours=110, car=True, extras={"lease_term_months": 36}),
    DemoHome("1bhk", "apartment", "full", lister_role="caretaker", rent=19000, deposit=100000,
             maintenance=1500, tenants=("bachelor_women",), floor=3, answered_hours=140),
    DemoHome("2bhk", "apartment", "full", rent=32000, deposit=200000, maintenance=3000,
             floor=2, answered_hours=6, pets=True),
    DemoHome("1rk", "house_portion", "unfurnished", rent=11000, deposit=50000,
             tenants=("bachelor_men",), floor=3, answered_hours=50),
    DemoHome("3bhk", "apartment", "full", lease=2500000, floor=5, answered_hours=30, car=True,
             extras={"lease_term_months": 36}),
    DemoHome("2bhk", "house_portion", "unfurnished", lister_role="broker", rent=26000,
             deposit=120000, broker_fee=13000, floor=1, answered_hours=90, veg_only=True),
    DemoHome("2bhk", "apartment", "semi", rent=30000, deposit=180000, maintenance=2800,
             tenants=("family", "bachelor_men", "bachelor_women"), floor=1, free_in_days=5,
             answered_hours=16),
    DemoHome("1bhk", "apartment", "full", rent=21000, deposit=105000, maintenance=1800,
             tenants=("bachelor_women", "family"), floor=4, answered_hours=60),
    DemoHome("3bhk", "independent_house", "semi", rent=45000, deposit=250000, floor=0,
             answered_hours=80, car=True, water=("municipal", "borewell")),
    DemoHome("2bhk", "apartment", "full", rent=34000, deposit=200000, maintenance=3200,
             tenants=("family",), floor=6, answered_hours=12, car=True, pets=False),
    DemoHome("1bhk", "independent_house", "semi", rent=18000, deposit=90000,
             tenants=("bachelor_men", "bachelor_women"), floor=1, answered_hours=36,
             water=("municipal", "borewell")),
    DemoHome("4bhk_plus", "villa", "full", rent=85000, deposit=500000, maintenance=6000,
             floor=0, answered_hours=26, car=True, pets=True),
    DemoHome("1rk", "apartment", "full", rent=13500, deposit=40000, maintenance=1000,
             tenants=("bachelor_women",), floor=2, answered_hours=10),
    DemoHome("2bhk", "house_portion", "semi", lister_role="caretaker", rent=23000,
             deposit=100000, tenants=("family", "bachelor_women"), floor=2, free_in_days=14,
             answered_hours=48),
    DemoHome("3bhk", "independent_house", "semi", rent=48000, deposit=250000, floor=1,
             answered_hours=56, car=True, water=("municipal", "borewell")),
    DemoHome("1bhk", "apartment", "unfurnished", lease=650000, floor=1, answered_hours=22,
             extras={"lease_term_months": 36}),
    DemoHome("2bhk", "apartment", "semi", lister_role="broker", rent=31000, deposit=180000,
             maintenance=2600, broker_fee=15500, floor=7, answered_hours=18, car=True),
    # Waiting for the reviewer (keep these last: --count N makes the first N, all shown).
    DemoHome("2bhk", "apartment", "semi", rent=27000, deposit=140000, maintenance=2200,
             tenants=("family", "bachelor_women"), floor=3, answered_hours=4, to_review=True),
    DemoHome("1bhk", "house_portion", "unfurnished", lister_role="broker", rent=17500,
             deposit=90000, broker_fee=17500, floor=1, answered_hours=8, to_review=True),
)  # fmt: skip


# Homes across Bengaluru (D-68) and beyond (D-69) [E]: to rent in well-known areas, and for sale.
CITY_HOMES = (
    DemoHome("2bhk", "apartment", "semi", rent=38000, deposit=200000, maintenance=3000,
             answered_hours=14, area="koramangala-4th-block-560034"),
    DemoHome("1bhk", "apartment", "full", rent=26000, deposit=120000, maintenance=2000,
             tenants=("bachelor_women", "family"), answered_hours=30, area="indiranagar-560008"),
    DemoHome("3bhk", "apartment", "semi", rent=45000, deposit=250000, maintenance=4000,
             answered_hours=22, car=True, area="whitefield-560066"),
    DemoHome("2bhk", "house_portion", "unfurnished", rent=21000, deposit=100000,
             tenants=("family", "bachelor_men"), answered_hours=40, area="electronic-city-560100"),
    DemoHome("1bhk", "independent_house", "semi", rent=17000, deposit=80000,
             tenants=("bachelor_men", "bachelor_women"), answered_hours=9, area="jayanagar-560011"),
    DemoHome("2bhk", "apartment", "semi", sale=78_00_000, maintenance=3500, answered_hours=18,
             car=True, area="whitefield-560066"),
    DemoHome("3bhk", "apartment", "full", sale=1_35_00_000, maintenance=5000, answered_hours=26,
             car=True, area="hebbal-560024"),
    DemoHome("4bhk_plus", "villa", "full", sale=2_40_00_000, maintenance=8000, floor=0,
             answered_hours=12, car=True, area="sarjapura-562125"),
    DemoHome("3bhk", "independent_house", "semi", sale=1_90_00_000, floor=0, answered_hours=34,
             car=True, area="jp-nagar-560078"),
    DemoHome("1bhk", "apartment", "unfurnished", sale=42_00_000, maintenance=1800,
             answered_hours=50, area="electronic-city-560100"),
    DemoHome("2bhk", "apartment", "semi", sale=68_00_000, maintenance=2500, answered_hours=20,
             area="yelahanka-560064"),
    # Beyond Bengaluru (D-69): To-Let works for any place in India.
    DemoHome("1bhk", "independent_house", "semi", rent=12000, deposit=50000,
             tenants=("bachelor_men", "bachelor_women"), answered_hours=16,
             area="mysuru-karnataka"),
    DemoHome("2bhk", "apartment", "semi", rent=24000, deposit=100000, maintenance=2500,
             answered_hours=28, area="aundh-maharashtra"),
    DemoHome("2bhk", "apartment", "full", sale=95_00_000, maintenance=3500, answered_hours=22,
             car=True, area="gachibowli-telangana"),
)  # fmt: skip
CITY_FIRST = 60  # their made-up numbers: +918000000060 on (the HSR homes use 01-29)


def demo_homes():
    return Listing.objects.filter(source=Source.DEMO)


def seed_city(*, with_clips: bool = False, defer_clips=None) -> list[Listing]:
    """The homes across Bengaluru (D-68), each once (a demo made before them gets them too)."""
    team, reviewer = demo_staff("field"), demo_staff("reviewer")
    made = []
    for k, spec in enumerate(CITY_HOMES):
        n = CITY_FIRST + k
        area = Locality.objects.filter(slug=spec.area, is_active=True).first()
        if (
            area is None
            or demo_homes().filter(field_note=f"Demo home {n}: drawn, not a real home.").exists()
        ):
            continue
        listing = _make_home(n, spec, area, team, reviewer)
        made.append(listing)
        if with_clips:
            add_clip(listing)
        elif defer_clips is not None:
            defer_clips(listing.pk)
    sample_views()
    return made


def phone_of(n: int) -> str:
    return f"+9180000000{n:02d}"


@dataclass
class SeedResult:
    made: list[Listing] = field(default_factory=list)
    clips_waiting: list[int] = field(default_factory=list)


def seed(count: int = len(HOMES), *, with_clips: bool = False, defer_clips=None) -> SeedResult:
    """Make `count` demo homes. `defer_clips(listing_id)` queues a clip for later (the job);
    with_clips draws them now instead."""
    team, reviewer = demo_staff("field"), demo_staff("reviewer")
    if not Locality.objects.exists():
        call_command("load_localities", verbosity=0)
    areas = _sectors()
    result = SeedResult()
    start = demo_homes().count()
    for i, spec in enumerate(HOMES[:count]):
        n = start + i + 1
        listing = _make_home(n, spec, areas[i % len(areas)], team, reviewer)
        result.made.append(listing)
        if with_clips:
            add_clip(listing)
        elif defer_clips is not None:
            defer_clips(listing.pk)
            result.clips_waiting.append(listing.pk)
    sample_views()
    return result


def sample_views(now=None) -> int:
    """The eye on a demo home (D-68): a week of made-up visits for a demo home that has none,
    and today's for each (keep_fresh adds a day every day). Returns the homes given a week."""
    today = timezone.localdate(now)
    weeks = 0
    for listing in demo_homes().filter(publication_state=PublicationState.PUBLISHED):
        rng = random.Random(f"demo-views:{listing.pk}")  # noqa: S311 - made-up visits
        if not ListingViewDay.objects.filter(listing=listing).exists():
            ListingViewDay.objects.bulk_create(
                ListingViewDay(
                    listing=listing, day=today - timedelta(days=back), views=rng.randint(6, 42)
                )
                for back in range(1, 8)
            )
            weeks += 1
        ListingViewDay.objects.get_or_create(
            listing=listing, day=today, defaults={"views": rng.randint(3, 20)}
        )
    return weeks


def _sectors() -> list[Locality]:
    sectors = list(
        Locality.objects.filter(
            parent__slug="hsr-layout", is_active=True, boundary__isnull=False
        ).order_by("slug")
    )
    if sectors:
        return sectors
    return list(Locality.objects.order_by("-boundary", "slug")[:1])


# The middle of HSR Layout, for an area without a drawn boundary (lng, lat).
HSR_MIDDLE = (77.6474, 12.9116)


def _point_in(area: Locality, rng: random.Random) -> Point:
    shape = area.boundary
    if shape is None and area.point is not None:  # an area that is a point (D-68): near it
        return Point(area.point.x + rng.uniform(-0.004, 0.004),
                     area.point.y + rng.uniform(-0.003, 0.003), srid=4326)  # fmt: skip
    if shape is None:
        return Point(HSR_MIDDLE[0] + rng.uniform(-0.004, 0.004),
                     HSR_MIDDLE[1] + rng.uniform(-0.003, 0.003), srid=4326)  # fmt: skip
    centre = shape.point_on_surface
    for _ in range(40):  # a spot near the middle, inside the sector
        dx, dy = rng.uniform(-0.004, 0.004), rng.uniform(-0.003, 0.003)
        candidate = Point(centre.x + dx, centre.y + dy, srid=4326)
        if shape.contains(candidate):
            return candidate
    return Point(centre.x, centre.y, srid=4326)


def _make_home(n: int, spec: DemoHome, area: Locality, team: User, reviewer: User) -> Listing:
    rng = random.Random(f"demo-home:{n}")  # noqa: S311 - made-up homes, not security
    now = timezone.now()
    answered = now - timedelta(hours=spec.answered_hours)
    with transaction.atomic():
        home = Home.objects.create(
            locality=area,
            location=_point_in(area, rng),
            address=f"Demo home {n}, a made-up street",
            building_name=f"Demo Nilaya {n}",
            home_type=spec.home_type,
            bhk=spec.bhk,
            floor_number=spec.floor,
            water_sources=list(spec.water),
            water_24x7=True,
            has_bike_parking=True,
            has_car_parking=spec.car,
        )
        lister = Lister.objects.create(
            display_name=f"Demo owner {n}", phone=phone_of(n), created_by=team
        )
        lease = spec.lease is not None
        sale = spec.sale is not None
        rented = not (lease or sale)
        listing = Listing.objects.create(
            home=home,
            lister=lister,
            lister_role=spec.lister_role,
            created_by=team,
            client_ref=uuid.uuid4(),  # as the team app makes it: so it lists the home
            source=Source.DEMO,
            board_spotted_on=timezone.localdate() - timedelta(days=rng.randint(2, 9)),
            listing_type="sale" if sale else "lease" if lease else "rent",
            rent_amount=spec.rent if rented else None,
            lease_amount=spec.lease,
            sale_amount=spec.sale,
            deposit_amount=spec.deposit if rented else None,
            maintenance_amount=spec.maintenance,
            brokerage_amount=spec.broker_fee,
            painting_charge_amount=None,
            other_charges_amount=0,
            notice_period_months=2 if rented else None,
            lock_in_months=rng.choice([0, 6, 11]) if rented else None,
            furnishing=spec.furnishing,
            tenant_types=None if sale else list(spec.tenants),
            food_preference="vegetarian_only" if spec.veg_only else "any",
            pets_allowed=spec.pets,
            max_occupants=None
            if sale
            else {"1rk": 2, "1bhk": 3, "2bhk": 4, "3bhk": 6, "4bhk_plus": 8}.get(spec.bhk),
            viewing_keys_with=rng.choice(["owner", "neighbour", "caretaker"]),
            viewing_times=rng.sample(["morning", "evening", "weekends", "call_first"], 2),
            field_note=f"Demo home {n}: drawn, not a real home.",
            **spec.extras,
        )
        for purpose in (
            ConsentPurpose.MEDIA_CAPTURE,
            ConsentPurpose.CONTACT_CALL,
            ConsentPurpose.CONTACT_WHATSAPP,
        ):
            ConsentRecord.objects.create(
                lister=lister,
                listing=listing,
                purpose=purpose,
                method=ConsentMethod.VERBAL_PHONE,
                notice_version=NOTICE,
                recorded_by=team,
            )
    _add_pictures(listing, n, spec, team)
    free_on = timezone.localdate() + timedelta(days=spec.free_in_days)
    lifecycle.confirm_availability(
        listing,
        by=team,
        source=ConfirmationSource.OWNER_CALL,
        state=(
            AvailabilityState.AVAILABLE_FROM
            if spec.free_in_days
            else AvailabilityState.AVAILABLE_NOW
        ),
        available_from=free_on if spec.free_in_days else None,
        occurred_at=answered,
        note="Demo home",
    )
    lifecycle.submit(listing, by=team)
    if spec.to_review:
        listing.refresh_from_db()
        return listing
    lifecycle.start_review(listing, by=reviewer)
    lifecycle.approve(listing, by=reviewer, note="Demo home")
    listing.refresh_from_db()
    return listing


def _upload(listing: Listing, by: User, kind: str, data: bytes, content_type: str, room: str = ""):
    media, _ticket = pipeline.start_upload(
        listing, by=by, kind=kind, content_type=content_type, size_bytes=len(data), room=room
    )
    storage.upload(media.original_key, data, content_type=content_type)
    media = pipeline.finish_upload(media, by=by)
    if media.status == MediaStatus.UPLOADED:  # a video: processed now (the job does it later)
        media = pipeline.process(media)
    if media.status != MediaStatus.READY:
        raise RuntimeError(f"demo media not ready: {kind} {room} {media.failure_code}")
    return media


def _jpeg(picture) -> bytes:
    out = BytesIO()
    picture.save(out, "JPEG", quality=86, optimize=True)
    return out.getvalue()


def _add_pictures(
    listing: Listing, n: int, spec: DemoHome, by: User, *, board: bool = True
) -> None:
    """The To-Let board (with the owner's number on it) and the rooms, uploaded by `by`."""
    if board:
        digits = phone_of(n).removeprefix("+91")
        drawn_board = board_picture(f"{digits[:5]} {digits[5:]}", seed=n)
        _upload(listing, by, MediaKind.BOARD_PHOTO, _jpeg(drawn_board), "image/jpeg")
    bhk = {"1rk": 1, "1bhk": 1, "2bhk": 2, "3bhk": 3, "4bhk_plus": 3}.get(spec.bhk, 2)
    with tempfile.TemporaryDirectory() as folder:
        drawn = render_home(
            HomeSpec(seed=n, bhk=bhk, furnishing=spec.furnishing, with_clip=False,
                     balcony=spec.home_type == "apartment"),
            Path(folder),
        )  # fmt: skip
        for path, kind in zip(drawn.photos, drawn.kinds, strict=True):
            _upload(listing, by, MediaKind.PHOTO, path.read_bytes(), "image/jpeg", ROOMS[kind])


def add_clip(listing: Listing) -> ListingMedia | None:
    """Draw the home's walkthrough from its own pictures and add it (the job, or --with-clips)."""
    if ListingMedia.objects.filter(listing=listing, kind=MediaKind.CLIP).exists():
        return None
    by = listing.created_by
    if pipeline.actor_for(listing, by) is None:
        # A home a tenant or neighbour shared (ADR-0011): our team adds its walkthrough, and
        # only with the owner's yes to photos and videos.
        if not _media_allowed(listing):
            return None
        by = demo_staff("field")
    photos = list(
        ListingMedia.objects.filter(
            listing=listing, kind=MediaKind.PHOTO, status=MediaStatus.READY
        ).order_by("created_at")
    )
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for i, media in enumerate(photos):
            path = Path(folder) / f"{i:02d}.jpg"
            with path.open("wb") as file:
                storage.download(media.original_key, file, max_bytes=media.max_bytes)
            paths.append(path)
        if not paths:
            return None
        clip = make_clip(paths, Path(folder) / "walkthrough.mp4")
        return _upload(listing, by, MediaKind.CLIP, clip.read_bytes(), "video/mp4", "hall")


def redraw_clips(*, since=None) -> int:
    """Every demo home's video again, from its own pictures (after the drawing changed), one
    home at a time. The old video goes through the pipeline's audited remove. `since`: leave a
    video made at or after this time (a run that stopped half-way goes on where it was); a home
    left without one gets it now."""
    drawn = 0
    for listing in demo_homes():
        clip = ListingMedia.objects.filter(listing=listing, kind=MediaKind.CLIP).first()
        if clip is not None and since is not None and clip.created_at >= since:
            continue
        if clip is not None:
            pipeline.remove(clip, by=demo_staff("field"))
        if add_clip(listing) is not None:
            drawn += 1
    return drawn


def _media_allowed(listing: Listing) -> bool:
    return (
        ConsentRecord.objects.active()
        .filter(listing=listing, purpose=ConsentPurpose.MEDIA_CAPTURE)
        .exists()
    )


def keep_fresh(now=None) -> int:
    """Demo homes never go stale in a running demo: the owner's "still free" again, daily."""
    now = now or timezone.now()
    team = demo_staff("field")
    done = 0
    kept = (  # shown, and waiting for the reviewer (so a late approval shows a fresh home)
        PublicationState.PUBLISHED,
        PublicationState.EXPIRED,
        PublicationState.SUBMITTED,
        PublicationState.IN_REVIEW,
    )
    for listing in demo_homes().filter(publication_state__in=kept):
        if listing.last_confirmed_at and listing.last_confirmed_at > now - timedelta(days=2):
            continue
        lifecycle.confirm_availability(
            listing,
            by=team,
            source=ConfirmationSource.OWNER_CALL,
            state=AvailabilityState.AVAILABLE_NOW,
            occurred_at=now - timedelta(hours=random.Random(listing.pk).randint(1, 30)),  # noqa: S311
            note="Demo home: still free",
        )
        done += 1
    # The demo's shared home that waits for its owner's yes keeps waiting (real ones close
    # after 7 days without an answer, ADR-0011).
    from apps.posting.models import Post  # the posting app builds on this one's homes

    Post.objects.filter(listing__source=Source.DEMO, sent_at__isnull=False, owner_answer="").update(
        asked_at=now
    )
    sample_views(now)
    return done


# A visitor's home on the tour stays this long (D-67): long enough to show a friend, short enough
# that the next visitor's Watch is not the same sample home again and again [E].
VISITOR_HOMES_STAY = timedelta(hours=12)


def tidy_visitor_homes(now=None, *, stay: timedelta = VISITOR_HOMES_STAY) -> int:
    """Demo mode: the homes visitors posted (not the seeded ones) come down after `stay`, through
    the lifecycle like any home taken down (the history says so). stay=0: all of them now.
    Drafts stay: they are never shown."""
    now = now or timezone.now()
    office = demo_staff("office")
    count = 0
    visitors = (
        Listing.objects.exclude(source=Source.DEMO)
        # A draft (a post never sent) is never shown, and has no owner to take it down for.
        .exclude(publication_state__in=(*CLOSED_PUBLICATION_STATES, PublicationState.DRAFT))
        .filter(created_at__lte=now - stay)
    )
    for listing in visitors:
        lifecycle.remove(
            listing,
            by=office,
            reason=StateReason.OWNER_WITHDREW,
            note="Demo: a visitor's home, taken down after the tour",
        )
        count += 1
    return count


def remove_all() -> int:
    """Take every demo home down (through the lifecycle, so the history says so). Their pictures
    stay in storage until the laptop's data is wiped (docker compose down -v)."""
    office = demo_staff("office")
    count = 0
    for listing in demo_homes().exclude(publication_state=PublicationState.REMOVED):
        lifecycle.remove(
            listing, by=office, reason=StateReason.OWNER_WITHDREW, note="Demo homes taken down"
        )
        count += 1
    return count


# --- Homes posted on the website (ADR-0011) ------------------------------------------------


@dataclass(frozen=True)
class DemoPost:
    relation: str  # "owner", "tenant" or "neighbour"
    home: DemoHome
    owner_said_yes: bool = True  # False: it waits for the owner's yes on /demo/phone/


POSTS = (
    DemoPost("owner", DemoHome("2bhk", "apartment", "semi", rent=29000, deposit=150000,
                               maintenance=2500, tenants=("family",), floor=3)),
    DemoPost("tenant", DemoHome("1bhk", "apartment", "full", rent=20000, deposit=100000,
                                maintenance=1500, tenants=("bachelor_women", "family"),
                                floor=2, free_in_days=12)),
    DemoPost("neighbour", DemoHome("2bhk", "house_portion", "unfurnished", rent=24000,
                                   deposit=100000, tenants=("family",), floor=1),
             owner_said_yes=False),
)  # fmt: skip


def poster_phone(n: int) -> str:
    """The made-up number of the person who shared demo home n (never called, as phone_of)."""
    return f"+9180000001{n:02d}"


def seed_posts(*, with_clips: bool = False, defer_clips=None) -> list:
    """Post the demo's website homes through the real steps (apps/posting/service.py)."""
    reviewer = demo_staff("reviewer")
    areas = _sectors()
    made = []
    for i, spec in enumerate(POSTS):
        n = demo_homes().count() + 1
        post = _post_home(n, spec, areas[(i * 3 + 1) % len(areas)], reviewer)
        made.append(post)
        if with_clips:
            add_clip(post.listing)
        elif defer_clips is not None:
            defer_clips(post.listing_id)
    return made


def _post_home(n: int, spec: DemoPost, area: Locality, reviewer: User):
    from apps.demo import phone
    from apps.outbox import messages
    from apps.outbox.models import OutboxMessage
    from apps.posting import service

    rng = random.Random(f"demo-post:{n}")  # noqa: S311 - made-up homes, not security
    home = spec.home
    owner = spec.relation == "owner"
    username = f"demo-{'owner' if owner else 'poster'}-{n}"
    poster = User.objects.filter(username=username).first() or User.objects.create_user(
        username=username, phone=phone_of(n) if owner else poster_phone(n)
    )  # no password: they sign in with the phone code, shown on screen in demo mode
    point = _point_in(area, rng)
    lease = home.lease is not None
    post = service.start(
        poster,
        service.Basics(
            relation=spec.relation,
            home_type=home.home_type,
            bhk=home.bhk,
            listing_type="lease" if lease else "rent",
            amount=home.lease if lease else home.rent,
            deposit=home.deposit,
            maintenance=home.maintenance,
            furnishing=home.furnishing,
            tenant_types=home.tenants,
            available_from=(
                timezone.localdate() + timedelta(days=home.free_in_days)
                if home.free_in_days
                else None
            ),
            lat=point.y,
            lng=point.x,
        ),
    )
    listing = post.listing
    _add_pictures(listing, n, home, poster, board=spec.relation == "neighbour")
    if owner:
        Lister.objects.filter(pk=listing.lister_id).update(display_name=f"Demo owner {n}")
    else:
        service.set_owner_number(post, phone_of(n), name=f"Demo owner {n}")
    # From here on it is a demo home: shown only in demo mode (D-57).
    Listing.objects.filter(pk=listing.pk).update(
        source=Source.DEMO, field_note=f"Demo home {n}: drawn, not a real home."
    )
    service.send(post)
    if not owner and spec.owner_said_yes:
        asked = OutboxMessage.objects.get(listing=listing, template=messages.OWNER_SHARED)
        phone.tap(asked, messages.SHOW_IT)  # the owner's yes, as on /demo/phone/
    listing.refresh_from_db()
    if spec.owner_said_yes and listing.publication_state != PublicationState.PUBLISHED:
        # A check asked for a person (drawn rooms can look alike): the demo's reviewer shows it.
        if listing.publication_state == PublicationState.SUBMITTED:
            lifecycle.start_review(listing, by=reviewer)
        lifecycle.approve(listing, by=reviewer, note="Demo home")
    post.refresh_from_db()
    return post
