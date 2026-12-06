"""What a home's page says (P4-I01, the F2-04/F2-05 designs), in one language.

`home_page(listing, lang)` turns a listing that seekers may see into plain words from the copy
deck (apps/core/words.py), ready for the template; the template adds no words of its own.

Privacy (plan §9.10, ADR-0005, D-19): only fields the data model classes PUBLIC are read, and
not all of them. Never the lister (name, phone), the address, the building's name, the map pin,
the team's note, the board photo or voice notes. The free-text fields (description, rules and
water notes, visiting hours, other charges) stay off the page too: our team types them in
English for the reviewer, and they could hold a name or a number (ADR-0009 §2.6). A seeker gets
the owner's number only through the phone-code flow (P4-I04).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from urllib.parse import quote, urlencode

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from django.utils.safestring import SafeString

from apps.core.icons import svg
from apps.core.money import group
from apps.core.words import ago, big_money, day_month, money, months, t
from apps.listings.models import (
    AvailabilityState,
    ConfirmationSource,
    HomeType,
    ListerRole,
    Listing,
    ListingType,
    Source,
    VerificationLevel,
)
from apps.media import pipeline, rules
from apps.media.models import ListingMedia, MediaKind
from apps.privacy.models import ConsentPurpose, ConsentRecord
from apps.seeker.area_map import AreaMap, draw

# The trust sentence for each kind of evidence (copy deck `trust.*`), and what it means.
OWNER_SOURCES = (
    ConfirmationSource.OWNER_CALL,
    ConfirmationSource.OWNER_WHATSAPP,
    ConfirmationSource.OWNER_APP,
    ConfirmationSource.OPS_CALL,
)
EXPLAIN = {
    ConfirmationSource.FIELD_VISIT: "trust.explain_visit",
    ConfirmationSource.SEEKER_OUTCOME: "trust.explain_seeker",
}
# The label turns amber on day 6 (docs/lifecycle-v1.md §5); from day 7 the home is not shown.
WARN_AFTER_DAYS = 6
HOME_TYPE_ICONS = {
    HomeType.HOUSE_PORTION: "house",
    HomeType.INDEPENDENT_HOUSE: "home",
    HomeType.APARTMENT: "apartment",
    HomeType.VILLA: "villa",
    HomeType.OTHER: "house",
}
TENANT_ICONS = {"family": "family_restroom", "bachelor_men": "person", "bachelor_women": "person"}
# A sample home drawn for demo mode (ADR-0010 D-55, D-57): marked as one wherever it shows.
DEMO_SOURCE = "demo"
AMOUNT = re.compile(r"₹[0-9,]+")


@dataclass(frozen=True)
class Tag:
    icon: str
    text: str

    @property
    def svg(self) -> SafeString:
        return svg(self.icon)


@dataclass(frozen=True)
class Photo:
    thumb: str
    display: str
    width: int
    height: int
    caption: str
    thumb_w: int  # each copy's real width, for srcset (the browser picks the smallest sharp one)
    display_w: int


@dataclass
class Page:
    lang: str
    other_lang: str
    title: str
    description: str
    image: str | None
    photos: list[Photo]
    photo_count: str
    photos_by: str | None
    video: dict | None
    price: str
    price_more: str | None
    deposit: str | None
    move_in: str
    move_in_more: str | None
    available: str
    place: str
    trust: str
    trust_warn: bool
    explain: list[str]
    lister: str
    who: list[Tag]
    about: list[Tag]
    water: list[Tag]
    parking: list[Tag]
    costs: list[tuple[str, str]]
    visit: list[Tag]
    locality: str
    area: AreaMap | None
    actions: list[dict] = field(default_factory=list)
    demo: bool = False  # a sample home (demo mode, ADR-0010 D-55)
    # Who put the home on To-Let (ADR-0011): its owner, a tenant or a neighbour, or our team.
    posted: str | None = None


def public_link(media: ListingMedia, copy: str) -> str | None:
    """One link per copy, handed out again for PUBLIC_LINK_REUSE (ADR-0009 §2.4): the phone's
    cache then knows the photos when the seeker comes back."""
    key = f"seeker:link:{media.public_id}:{copy}"
    link = cache.get(key)
    if link is None:
        link = pipeline.view_url(
            media,
            copy,
            expires=rules.PUBLIC_LINK_TTL,
            cache_control=rules.PUBLIC_LINK_CACHE_CONTROL,
        )
        if link:
            cache.set(key, link, timeout=int(rules.PUBLIC_LINK_REUSE.total_seconds()))
    return link


def copy_width(media: ListingMedia, long_side: int) -> int:
    """The width of a copy made with `long_side` (apps/media/images.py `webp_copy`: the long
    side shrinks to it, never grows; the shape stays)."""
    width, height = media.width or 0, media.height or 0
    if not width or not height:
        return long_side
    return max(1, round(width * min(1.0, long_side / max(width, height))))


def room_name(media: ListingMedia, lang: str) -> str:
    name = t(f"choice.room.{media.room}", lang) if media.room else ""
    return f"{name} {media.room_number}" if media.room_number and media.room_number > 1 else name


def amount_or_ask(amount: int | None, lang: str) -> str:
    """D-25 / D-28: NULL = not known yet ("Ask owner"); 0 = none."""
    if amount is None:
        return t("common.ask_owner", lang)
    return t("common.none", lang) if amount == 0 else money(amount, lang)


def months_or_ask(n: int | None, lang: str) -> str:
    if n is None:
        return t("common.ask_owner", lang)
    return t("common.none", lang) if n == 0 else months(n, lang)


def plain_number(value: Decimal) -> str:
    return str(int(value)) if value == value.to_integral_value() else f"{value.normalize():f}"


def has_consent(listing: Listing, purpose: str) -> bool:
    """The owner said yes to showing their number for this channel (D-19, D-26): for this
    listing, or for all their listings."""
    if listing.lister_id is None:
        return False
    return (
        ConsentRecord.objects.active()
        .filter(lister_id=listing.lister_id, purpose=purpose)
        .filter(Q(listing=listing) | Q(listing__isnull=True))
        .exists()
    )


def channels_of(listings: list[Listing]) -> dict[int, tuple[bool, bool]]:
    """`has_consent` for calls and WhatsApp of many listings in one query: {listing pk: (call,
    WhatsApp)} (Watch draws 8 homes at once, ADR-0010 D-53)."""
    purposes = (ConsentPurpose.CONTACT_CALL, ConsentPurpose.CONTACT_WHATSAPP)
    listers = {listing.lister_id for listing in listings if listing.lister_id}
    yeses = set(
        ConsentRecord.objects.active()
        .filter(lister_id__in=listers, purpose__in=purposes)
        .filter(Q(listing__in=listings) | Q(listing__isnull=True))
        .values_list("lister_id", "listing_id", "purpose")
    )
    found = {}
    for listing in listings:
        call, whatsapp = (
            any((listing.lister_id, where, purpose) in yeses for where in (listing.pk, None))
            for purpose in purposes
        )
        found[listing.pk] = (call, whatsapp)
    return found


def contact_actions(listing: Listing, lang: str, *, call: bool, whatsapp: bool) -> list[dict]:
    """The buttons (D-19, D-26): only the channels the owner said yes to; the first is the main
    one. Each opens the phone code, then the number (P4-I04, apps/seeker/phone_views.py)."""
    _lister, call_words = lister_words(listing, lang)
    contact = f"/homes/{listing.public_id}/contact/"
    buttons = []
    if call:
        buttons.append(("call", call_words, "btn-call", f"{contact}?via=call"))
    if whatsapp:
        style = "" if buttons else "btn-primary"
        buttons.append(("chat", t("listing.whatsapp", lang), style, f"{contact}?via=whatsapp"))
    if not buttons:  # the owner allowed no number: we connect them ourselves
        buttons.append(("support_agent", t("help.title", lang), "btn-primary", "#help"))
    return [
        {"svg": svg(icon), "text": text, "style": style, "href": href, "main": n == 0}
        for n, (icon, text, style, href) in enumerate(buttons)
    ]


def share_title(listing: Listing, lang: str) -> str:
    """ "2 BHK in HSR Layout Sector 2 · ₹22,000 a month": the page's title, the WhatsApp
    preview's title and the start of a shared message."""
    price, _more = price_lines(listing, lang)
    bhk = t(f"choice.bhk.{listing.home.bhk}", lang)
    return t("listing.share_title", lang, bhk=bhk, area=listing.home.locality.name, price=price)


def share_href(title: str, address: str, lang: str) -> str:
    """Share on WhatsApp with no script and no account (ADR-0010 D-54): wa.me opens the app with
    the words and the home's address typed, and the person picks who gets it."""
    words = f"{t('share.text', lang, home=title)} {address}"
    return "https://wa.me/?" + urlencode({"text": words}, quote_via=quote)


def split_amount(words: str) -> tuple[str, str, str]:
    """ "₹22,000 a month" -> ("", "₹22,000", " a month"), so the amount can be drawn bigger in
    either language ("ತಿಂಗಳಿಗೆ ₹22,000" -> ("ತಿಂಗಳಿಗೆ ", "₹22,000", ""))."""
    found = AMOUNT.search(words)
    if found is None:
        return words, "", ""
    return words[: found.start()], found.group(), words[found.end() :]


def area_name(locality) -> str:
    """ "HSR Layout Sector 2" -> "Sector 2" when its parent's name comes first (as on the area
    page); any other name as it is."""
    parent = locality.parent
    if parent is not None and locality.name.startswith(parent.name):
        return locality.name.removeprefix(parent.name).strip() or locality.name
    return locality.name


def is_demo(listing: Listing) -> bool:
    return listing.source == DEMO_SOURCE


def availability(listing: Listing, lang: str, today) -> str:
    """ "Free now" / "Free from 1 Dec" / "Free after 1 Dec"; a date already passed = free now."""
    state = listing.availability_state
    if state == AvailabilityState.AVAILABLE_FROM and listing.available_from > today:
        return t("availability.available_from", lang, date=day_month(listing.available_from, lang))
    if state == AvailabilityState.OCCUPIED_UNTIL and listing.occupied_until >= today:
        return t("availability.occupied_until", lang, date=day_month(listing.occupied_until, lang))
    return t("availability.available_now", lang)


def lister_words(listing: Listing, lang: str) -> tuple[str, str]:
    """Who lists (D-47) and the call button's words that follow it."""
    if listing.lister_role == ListerRole.BROKER:
        fee = listing.brokerage_amount or 0  # never None here: for_seekers() hides those
        return t("listing.by_broker", lang, amount=group(fee)), t("listing.call_broker", lang)
    if listing.lister_role == ListerRole.CARETAKER:
        return t("listing.by_caretaker", lang), t("listing.call_caretaker", lang)
    return t("listing.by_owner", lang), t("listing.call_owner", lang)


def price_lines(listing: Listing, lang: str) -> tuple[str, str | None]:
    """The biggest line, and for a lease with a monthly rent too, the rent under it."""
    if listing.listing_type == ListingType.SALE:  # D-68: "₹85 lakh", and "For sale" under it
        return big_money(listing.sale_amount or 0, lang), t("listing.for_sale", lang)
    if listing.listing_type == ListingType.LEASE:
        amount = group(listing.lease_amount or 0)
        if listing.lease_term_months:
            big = t("listing.lease", lang, amount=amount, n=listing.lease_term_months)
        else:
            big = t("listing.lease_only", lang, amount=amount)
        more = None
        if listing.rent_amount:
            more = t("listing.rent", lang, amount=group(listing.rent_amount))
        return big, more
    return t("listing.rent", lang, amount=group(listing.rent_amount or 0)), None


def deposit_line(listing: Listing, lang: str) -> str | None:
    if listing.listing_type != ListingType.RENT:
        return None  # a lease's amount is its deposit (the database allows no second one)
    if listing.deposit_amount is None:
        return t("listing.deposit_ask", lang)
    line = t("listing.deposit", lang, amount=group(listing.deposit_amount))
    if listing.deposit_months:
        n = plain_number(listing.deposit_months)
        line += " · " + t("listing.deposit_months", lang, n=n)
    return line


def trust_words(listing: Listing, lang: str, now: datetime) -> tuple[str, bool, list[str]]:
    """The trust sentence with its date (D-08), whether it turns amber, and what it means."""
    source = listing.last_confirmed_source or ConfirmationSource.OWNER_CALL
    when = listing.last_confirmed_at
    sentence = t(f"trust.{source}", lang, when=ago(when, lang, now))
    days = (now - when).days
    explain_key = EXPLAIN.get(source, "trust.explain_body")
    local_day = timezone.localtime(when).date()
    explain = [t(explain_key, lang, date=day_month(local_day, lang))]
    if listing.verification_level != VerificationLevel.DOCUMENT_CHECKED:
        explain.append(t("trust.explain_no_papers", lang))
    return sentence, days >= WARN_AFTER_DAYS, explain


def posted_by(listing: Listing) -> str:
    """ "owner", "tenant" or "neighbour" for a home posted on the website (ADR-0011), "team"
    for one our team found on a To-Let board, else ""."""
    from apps.posting.models import Post  # posting's service imports this app's contact code

    relation = Post.objects.filter(listing=listing).values_list("relation", flat=True).first()
    if relation:
        return relation
    return "team" if listing.source == Source.TO_LET_BOARD else ""


def who_tags(listing: Listing, lang: str) -> list[Tag]:
    tags = [
        Tag(TENANT_ICONS[v], t(f"choice.tenant_type.{v}", lang)) for v in listing.tenant_types or []
    ]
    if not listing.tenant_types:
        tags.append(Tag("family_restroom", t("common.ask_owner", lang)))
    if listing.food_preference:
        tags.append(Tag("restaurant", t(f"choice.food_preference.{listing.food_preference}", lang)))
    pets = {True: "listing.pets_yes", False: "listing.pets_no", None: "listing.pets_ask"}
    tags.append(Tag("pets", t(pets[listing.pets_allowed], lang)))
    if listing.max_occupants is None:
        tags.append(Tag("groups", t("common.ask_owner", lang)))
    elif listing.max_occupants == 0:
        tags.append(Tag("groups", t("listing.max_people_any", lang)))
    else:
        tags.append(Tag("groups", t("listing.max_people", lang, n=listing.max_occupants)))
    return tags


def about_tags(listing: Listing, lang: str) -> list[Tag]:
    home = listing.home
    tags = [
        Tag(
            HOME_TYPE_ICONS.get(home.home_type, "house"),
            t(f"choice.home_type.{home.home_type}", lang),
        )
    ]
    if home.floor_number is not None:
        floor = (
            t("listing.floor_ground", lang)
            if home.floor_number == 0
            else t("listing.floor", lang, n=home.floor_number)
        )
        tags.append(Tag("stairs", floor))
    if listing.furnishing:
        tags.append(Tag("weekend", t(f"choice.furnishing.{listing.furnishing}", lang)))
    return tags


def water_tags(listing: Listing, lang: str) -> list[Tag]:
    home = listing.home
    if not home.water_sources:
        return [Tag("water_drop", t("common.ask_owner", lang))]
    tags = [Tag("water_drop", t(f"choice.water_source.{v}", lang)) for v in home.water_sources]
    if home.water_24x7:
        tags.append(Tag("schedule", t("listing.water_all_day", lang)))
    return tags


def parking_tags(listing: Listing, lang: str) -> list[Tag]:
    home = listing.home
    tags = []
    if home.has_bike_parking:
        tags.append(Tag("two_wheeler", t("listing.parking_bike", lang)))
    if home.has_car_parking:
        tags.append(Tag("directions_car", t("listing.parking_car", lang)))
    if tags:
        return tags
    if home.has_bike_parking is False and home.has_car_parking is False:
        return [Tag("block", t("listing.parking_none", lang))]
    return [Tag("two_wheeler", t("common.ask_owner", lang))]


def move_in_line(listing: Listing, lang: str) -> str:
    """ "Total to move in: ₹…" for rent and lease; a home for sale: talk about the price."""
    if listing.listing_type == ListingType.SALE:
        return t("listing.sale_talk", lang)
    return t("listing.move_in", lang, amount=group(listing.upfront_cost().known_total))


def cost_rows(listing: Listing, lang: str) -> list[tuple[str, str]]:
    rows = []
    if listing.listing_type == ListingType.SALE:
        rows.append((t("listing.cost.price", lang), amount_or_ask(listing.sale_amount, lang)))
        rows.append(
            (t("listing.cost.maintenance", lang), amount_or_ask(listing.maintenance_amount, lang))
        )
        broker_fee = listing.brokerage_amount if listing.lister_role == ListerRole.BROKER else 0
        rows.append((t("listing.cost.broker_fee", lang), amount_or_ask(broker_fee, lang)))
        return rows
    if listing.listing_type == ListingType.LEASE:
        rows.append((t("listing.cost.lease", lang), amount_or_ask(listing.lease_amount, lang)))
        rows.append(
            (t("listing.cost.lease_term", lang), months_or_ask(listing.lease_term_months, lang))
        )
        if listing.rent_amount is not None:
            rows.append((t("listing.cost.rent", lang), amount_or_ask(listing.rent_amount, lang)))
    else:
        rows.append((t("listing.cost.rent", lang), amount_or_ask(listing.rent_amount, lang)))
        rows.append((t("listing.cost.deposit", lang), amount_or_ask(listing.deposit_amount, lang)))
    rows.append(
        (t("listing.cost.maintenance", lang), amount_or_ask(listing.maintenance_amount, lang))
    )
    broker_fee = listing.brokerage_amount if listing.lister_role == ListerRole.BROKER else 0
    rows.append((t("listing.cost.broker_fee", lang), amount_or_ask(broker_fee, lang)))
    rows.append(
        (t("listing.cost.painting", lang), amount_or_ask(listing.painting_charge_amount, lang))
    )
    rows.append((t("listing.cost.other", lang), amount_or_ask(listing.other_charges_amount, lang)))
    rows.append((t("listing.cost.notice", lang), months_or_ask(listing.notice_period_months, lang)))
    rows.append((t("listing.cost.lock_in", lang), months_or_ask(listing.lock_in_months, lang)))
    return rows


def visit_tags(listing: Listing, lang: str) -> list[Tag]:
    keys_with = (
        t(f"choice.keys_with.{listing.viewing_keys_with}", lang)
        if listing.viewing_keys_with
        else t("common.ask_owner", lang)
    )
    times = (
        ", ".join(t(f"visit.{v}", lang) for v in listing.viewing_times)
        if listing.viewing_times
        else t("common.ask_owner", lang)
    )
    return [
        Tag("key", t("listing.keys", lang, who=keys_with)),
        Tag("schedule", t("listing.visit_time", lang, hours=times)),
    ]


def media_of(listing: Listing, lang: str) -> tuple[list[Photo], dict | None, datetime | None]:
    """The public photos (the first is the cover) and the first video; never the board photo
    or a voice note (`public()` = ready photos and clips, under the owner's media consent)."""
    photos, video, newest = [], None, None
    for media in ListingMedia.objects.public().filter(listing=listing):
        if media.captured_at and (newest is None or media.captured_at > newest):
            newest = media.captured_at
        if media.kind == MediaKind.CLIP:
            if video is None:
                seconds = round(media.duration_seconds or 0)
                video = {
                    "src": public_link(media, "clip"),
                    # The small copy: the poster shows before anyone taps play.
                    "poster": public_link(media, "thumb"),
                    "label": t(
                        "listing.video", lang, duration=f"{seconds // 60}:{seconds % 60:02d}"
                    ),
                }
            continue
        thumb, display = public_link(media, "thumb"), public_link(media, "display")
        if thumb and display:
            photos.append(
                Photo(
                    thumb,
                    display,
                    media.width or 4,
                    media.height or 3,
                    room_name(media, lang),
                    copy_width(media, rules.THUMB_LONG_SIDE),
                    copy_width(media, rules.DISPLAY_LONG_SIDE),
                )
            )
    return photos, video, newest


def home_page(listing: Listing, lang: str, now: datetime | None = None) -> Page:
    now = now or timezone.now()
    today = timezone.localdate(now)
    home = listing.home
    photos, video, newest = media_of(listing, lang)
    posted = posted_by(listing)
    price, price_more = price_lines(listing, lang)
    upfront = listing.upfront_cost()
    trust, trust_warn, explain = trust_words(listing, lang, now)
    lister, call_words = lister_words(listing, lang)
    bhk = t(f"choice.bhk.{home.bhk}", lang)
    locality = home.locality.name  # OpenStreetMap's name, the same in both languages for now
    deposit = deposit_line(listing, lang)
    available = availability(listing, lang, today)
    move_in = move_in_line(listing, lang)

    # The buttons (D-19, D-26): only the channels the owner said yes to; the first is the main
    # one. Each opens the phone code, then the number (P4-I04, apps/seeker/phone_views.py).
    contact = f"/homes/{listing.public_id}/contact/"
    buttons = []
    if has_consent(listing, ConsentPurpose.CONTACT_CALL):
        buttons.append(("call", call_words, "btn-call", f"{contact}?via=call"))
    if has_consent(listing, ConsentPurpose.CONTACT_WHATSAPP):
        style = "" if buttons else "btn-primary"
        buttons.append(("chat", t("listing.whatsapp", lang), style, f"{contact}?via=whatsapp"))
    if not buttons:  # the owner allowed no number: we connect them ourselves
        buttons.append(("support_agent", t("help.title", lang), "btn-primary", "#help"))
    actions = [
        {"svg": svg(icon), "text": text, "style": style, "href": href, "main": n == 0}
        for n, (icon, text, style, href) in enumerate(buttons)
    ]

    count = len(photos)
    photo_count = (
        t("listing.no_photos", lang)
        if count == 0
        else t("listing.photo_one", lang)
        if count == 1
        else t("listing.photo_count", lang, n=count)
    )
    return Page(
        lang=lang,
        other_lang="kn" if lang == "en" else "en",
        title=t("listing.share_title", lang, bhk=bhk, area=locality, price=price),
        description=" · ".join(part for part in (deposit, move_in, available, trust) if part),
        image=photos[0].thumb if photos else None,
        photos=photos,
        photo_count=photo_count,
        photos_by=(
            t(
                "listing.photos_by_team",
                lang,
                date=day_month(timezone.localtime(newest).date(), lang),
            )
            # Only our team's photos say so: a posted home's video is its poster's.
            if newest and posted in ("team", "")
            else None
        ),
        video=video,
        price=price,
        price_more=price_more,
        deposit=deposit,
        move_in=move_in,
        move_in_more=t("listing.move_in_more", lang) if upfront.missing else None,
        available=available,
        place=f"{locality} · {bhk}",
        trust=trust,
        trust_warn=trust_warn,
        explain=explain,
        lister=lister,
        who=who_tags(listing, lang),
        about=about_tags(listing, lang),
        water=water_tags(listing, lang),
        parking=parking_tags(listing, lang),
        costs=cost_rows(listing, lang),
        visit=visit_tags(listing, lang),
        locality=locality,
        area=draw(home),
        actions=actions,
        posted=t(f"seeker.posted.{posted}", lang) if posted else None,
    )
