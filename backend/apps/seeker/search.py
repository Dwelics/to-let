"""Search for seekers (P4-I02, ADR-0009 §2.9, the F2-01/F2-02/F2-03/F2-10 designs).

A search is a plain GET address, e.g. /homes/?type=rent&bhk=2bhk&max=25000: it works with no
script, the back button works, and it can be shared on WhatsApp like a home's page.

`Search.from_query(request.GET)` reads it; anything unknown or out of range means "any" (never an
error page). `Search.homes()` starts from `Listing.objects.for_seekers()` (D-47) and adds each
choice; the choices combine (AND). A choice counts only a fact we know: a home whose deposit or
"who can live here" is unknown ("Ask owner") is not shown for a search that asks for it.

Order (docs/lifecycle-v1.md §5): the newest owner's answer first, which is also the ranking's
buckets (≤ 3 days, 4-5 days, 6 days).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from urllib.parse import urlencode

from django.contrib.gis.geos import Point
from django.db.models import QuerySet
from django.utils import timezone

from apps.core.money import group
from apps.core.words import money, t
from apps.geo.masking import PUBLIC_RADIUS_M
from apps.listings.models import Bhk, Listing, ListingType, Locality, TenantType
from apps.media.models import ListingMedia, MediaKind
from apps.seeker import page as home_words
from apps.seeker.area_map import metres_between
from apps.seeker.page import Tag, public_link

# The budget chips [E] (F2-01; plan §2.3: 2 BHK in HSR ≈ ₹20,000-30,000 a month; leases in lakh).
RENT_BUDGETS = (10_000, 15_000, 20_000, 25_000, 35_000, 50_000)
LEASE_BUDGETS = (5_00_000, 10_00_000, 15_00_000, 20_00_000, 30_00_000)
DEPOSIT_BUDGETS = (50_000, 1_00_000, 1_50_000, 2_00_000)
BUDGETS = {ListingType.RENT: RENT_BUDGETS, ListingType.LEASE: LEASE_BUDGETS}
PER_PAGE = 20  # [E] a cheap phone shows 20 cards quickly; "Show more homes" for the rest
MAX_PAGE = 50


def amount_words(amount: int, listing_type: str, lang: str) -> str:
    """₹25,000 for rent; ₹10 lakh for a lease (how people say lease amounts, F2-01)."""
    if listing_type == ListingType.LEASE and amount % 1_00_000 == 0:
        return t("fmt.lakh", lang, n=amount // 1_00_000)
    return money(amount, lang)


def homes_words(n: int, lang: str) -> str:
    return t("seeker.map.count_one", lang) if n == 1 else t("seeker.map.count", lang, n=n)


def _choice(value: str | None, allowed) -> str | None:
    return value if value in set(allowed) else None


def _amount(value: str | None, allowed: tuple[int, ...]) -> int | None:
    return int(value) if value and value.isdigit() and int(value) in allowed else None


@dataclass(frozen=True)
class Search:
    listing_type: str = ListingType.RENT
    bhk: str | None = None
    max_amount: int | None = None  # the rent a month, or the lease amount
    max_deposit: int | None = None  # rent only
    tenant: str | None = None
    area: Locality | None = None
    page: int = 1

    @classmethod
    def from_query(cls, query) -> Search:
        listing_type = _choice(query.get("type"), ListingType.values) or ListingType.RENT
        area = None
        if query.get("area"):
            area = Locality.objects.filter(slug=query.get("area"), is_active=True).first()
        page = query.get("page", "")
        return cls(
            listing_type=listing_type,
            bhk=_choice(query.get("bhk"), Bhk.values),
            # A budget from the other kind's chips (the form keeps one checked) means "any".
            max_amount=_amount(query.get("max"), BUDGETS[listing_type]),
            max_deposit=(
                _amount(query.get("deposit"), DEPOSIT_BUDGETS)
                if listing_type == ListingType.RENT
                else None
            ),
            tenant=_choice(query.get("who"), TenantType.values),
            area=area,
            page=min(int(page), MAX_PAGE) if page.isdigit() and int(page) > 0 else 1,
        )

    # --- The address ---------------------------------------------------------------------
    def params(self, **changes) -> dict[str, str]:
        """The query for this search (with `changes`), only the choices made; no page 1."""
        s = replace(self, **changes)
        values = {
            "type": s.listing_type,
            "bhk": s.bhk,
            "max": s.max_amount,
            "deposit": s.max_deposit,
            "who": s.tenant,
            "area": s.area.slug if s.area else None,
            "page": s.page if s.page > 1 else None,
        }
        return {k: str(v) for k, v in values.items() if v is not None}

    def query(self, **changes) -> str:
        return urlencode(self.params(**changes))

    # --- The homes -----------------------------------------------------------------------
    def homes(self, now=None) -> QuerySet[Listing]:
        homes = Listing.objects.for_seekers(now).filter(listing_type=self.listing_type)
        if self.bhk:
            homes = homes.filter(home__bhk=self.bhk)
        if self.max_amount is not None:
            field = "lease_amount" if self.listing_type == ListingType.LEASE else "rent_amount"
            homes = homes.filter(**{f"{field}__lte": self.max_amount})
        if self.max_deposit is not None:
            homes = homes.filter(deposit_amount__lte=self.max_deposit)
        if self.tenant:
            homes = homes.filter(tenant_types__contains=[self.tenant])
        if self.area is not None:
            homes = homes.in_locality(self.area)
        return homes.order_by("-last_confirmed_at", "pk")

    # --- Words -----------------------------------------------------------------------------
    def summary(self, lang: str) -> str:
        """ "2 BHK · Rent up to ₹25,000 · Family" (what was asked, in the deck's words)."""
        parts = [
            t(f"choice.bhk.{self.bhk}", lang) if self.bhk else t("seeker.filter.any_size", lang)
        ]
        kind = t(f"choice.listing_type.{self.listing_type}", lang)
        if self.max_amount is not None:
            words = amount_words(self.max_amount, self.listing_type, lang)
            kind += " " + t("seeker.filter.up_to", lang, amount=words)
        parts.append(kind)
        if self.max_deposit is not None:
            parts.append(
                t("seeker.filter.deposit_up_to", lang, amount=money(self.max_deposit, lang))
            )
        if self.tenant:
            parts.append(t(f"choice.tenant_type.{self.tenant}", lang))
        if self.area is not None:
            parts.append(self.area.name)
        return " · ".join(parts)

    def nearby(self, lang: str, now=None) -> list[dict]:
        """F2-10: never a dead end. Searches close to this one that have homes, with counts:
        the next two bigger budgets, then any size, then everything free now."""
        options: list[dict] = []
        if self.max_amount is not None:
            for bigger in [b for b in BUDGETS[self.listing_type] if b > self.max_amount]:
                n = replace(self, max_amount=bigger, page=1).homes(now).count()
                if n:
                    words = amount_words(bigger, self.listing_type, lang)
                    options.append(
                        {
                            "query": self.query(max_amount=bigger, page=1),
                            "text": t(
                                "seeker.empty.option_up_to",
                                lang,
                                amount=words,
                                homes=homes_words(n, lang),
                            ),
                        }
                    )
                if len(options) == 2:
                    break
        if self.bhk:
            n = replace(self, bhk=None, page=1).homes(now).count()
            if n:
                options.append(
                    {
                        "query": self.query(bhk=None, page=1),
                        "text": t("seeker.empty.option_any_size", lang, homes=homes_words(n, lang)),
                    }
                )
        if not options:
            everything = Search(listing_type=self.listing_type)
            n = everything.homes(now).count()
            if n:
                options.append(
                    {
                        "query": everything.query(),
                        "text": t("seeker.empty.option_all", lang, homes=homes_words(n, lang)),
                    }
                )
        return options

    def empty_body(self, lang: str) -> str:
        if self.bhk and self.max_amount is not None and self.listing_type == ListingType.RENT:
            return t(
                "seeker.empty.body",
                lang,
                bhk=t(f"choice.bhk.{self.bhk}", lang),
                amount=group(self.max_amount),
            )
        return t("seeker.empty.body_any", lang)


# --- Cards (F2-02) ------------------------------------------------------------------------
@dataclass(frozen=True)
class Card:
    href: str
    image: str | None
    image_w: int
    image_h: int
    photo_count: str
    price: str
    deposit: str | None
    move_in: str
    available: str
    place: str
    trust: str
    trust_warn: bool
    lister: str
    tags: list[Tag]


def _covers(listings: list[Listing]) -> dict[int, tuple[ListingMedia | None, int]]:
    """Each listing's cover (its first public item) and how many public photos it has: one
    query for the whole page."""
    found: dict[int, tuple[ListingMedia | None, int]] = {}
    for media in ListingMedia.objects.public().filter(listing__in=listings):
        cover, photos = found.get(media.listing_id, (None, 0))
        found[media.listing_id] = (
            cover or media,
            photos + (1 if media.kind == MediaKind.PHOTO else 0),
        )
    return found


def cards(listings: list[Listing], lang: str, now=None) -> list[Card]:
    now = now or timezone.now()
    today = timezone.localdate(now)
    covers = _covers(listings)
    result = []
    for listing in listings:
        cover, photos = covers.get(listing.pk, (None, 0))
        price, _more = home_words.price_lines(listing, lang)
        trust, warn, _explain = home_words.trust_words(listing, lang, now)
        lister, _call = home_words.lister_words(listing, lang)
        tags = [
            Tag(home_words.TENANT_ICONS[v], t(f"choice.tenant_type.{v}", lang))
            for v in listing.tenant_types or []
        ]
        tags += [tag for tag in home_words.parking_tags(listing, lang) if tag.icon != "block"]
        if photos == 0:
            count = t("listing.no_photos", lang)
        elif photos == 1:
            count = t("listing.photo_one", lang)
        else:
            count = t("listing.photo_count", lang, n=photos)
        result.append(
            Card(
                href=f"/homes/{listing.public_id}/",
                image=public_link(cover, "thumb") if cover else None,
                image_w=(cover.width or 4) if cover else 4,
                image_h=(cover.height or 3) if cover else 3,
                photo_count=count,
                price=price,
                deposit=home_words.deposit_line(listing, lang),
                move_in=t(
                    "listing.move_in", lang, amount=group(listing.upfront_cost().known_total)
                ),
                available=home_words.availability(listing, lang, today),
                place=listing.home.locality.name,
                trust=trust,
                trust_warn=warn,
                lister=lister,
                tags=tags,
            )
        )
    return result


# --- The map (F2-03) ---------------------------------------------------------------------
MERGE_WITHIN_M = 600  # [E] closer circles than this become one, so their counts don't overlap


def cells(listings) -> list[tuple]:
    """(centre, how many homes, the locality most of them are in, radius in metres) per circle.
    Homes in one cell share their public point (ADR-0005); cells closer than MERGE_WITHIN_M
    merge into one circle that still covers each cell's own circle."""
    groups: list[dict] = []
    for listing in listings:
        point = listing.home.public_point
        if point is None:
            continue
        for g in groups:
            if metres_between(g["centre"], point) <= MERGE_WITHIN_M:
                g["homes"].append(listing)
                xs = [h.home.public_point.x for h in g["homes"]]
                ys = [h.home.public_point.y for h in g["homes"]]
                g["centre"] = Point(sum(xs) / len(xs), sum(ys) / len(ys), srid=4326)
                break
        else:
            groups.append({"centre": point, "homes": [listing]})
    out = []
    for g in groups:
        locality = Counter(h.home.locality for h in g["homes"]).most_common(1)[0][0]
        reach = max(metres_between(g["centre"], h.home.public_point) for h in g["homes"])
        out.append((g["centre"], len(g["homes"]), locality, round(PUBLIC_RADIUS_M + reach)))
    return out
