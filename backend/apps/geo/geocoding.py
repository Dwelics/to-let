"""Place search behind one interface (ADR-0005 §5).

v1 backend = our own gazetteer: the active localities with their names, slugs and aliases
(English + Kannada, from OpenStreetMap). It powers the locality search box (P4-I02) at ₹0 and
with no outside service, so it is fine in production too.

Not used (ADR-0005 §5): the public Nominatim service. Its usage policy forbids search-as-you-type
("auto-complete search"), allows at most 1 request a second and asks for caching and a way to
switch it off. Typed street addresses (owner self-listing, P4-I09) need a real geocoder, chosen
at deploy time behind this interface (D-15).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Protocol

from django.contrib.gis.geos import MultiPolygon, Point
from django.core.cache import cache
from django.db.models import Case, IntegerField, Value, When
from django.db.models.functions import Length

from apps.geo.areas import KIND_ORDER
from apps.listings.models import Listing, Locality

# Zero-width (non-)joiners: Kannada spellings with and without them are the same word.
_INVISIBLE = dict.fromkeys(map(ord, "‌‍"))


@dataclass(frozen=True)
class Place:
    slug: str
    name: str
    parent_name: str | None
    point: Point | None  # a public point inside the area (for "near here" searches)
    boundary: MultiPolygon | None
    name_kn: str = ""
    pincode: str = ""
    district: str = ""
    state: str = ""


class Geocoder(Protocol):
    def search(self, text: str, *, limit: int = 5) -> list[Place]:
        """Places matching what a person typed, best first."""
        ...


def search_text_of(locality: Locality) -> str:
    """ " koramangala ಕೋರಮಂಗಲ 560095 ... ": every searchable word once, each after a space."""
    seen: list[str] = []
    names = (locality.name, locality.name_kn, locality.slug.replace("-", " "), *locality.aliases)
    for name in (*names, locality.pincode):
        for word in words(name or ""):
            if word not in seen:
                seen.append(word)
    return f" {' '.join(seen)} " if seen else ""


# The database finds candidates (every typed word starts a word); Python ranks this many.
CANDIDATES = 400
HOME_REGIONS_CACHE = "geo:home-regions"
HOME_REGIONS_SECONDS = 300


def home_regions() -> tuple[set[str], set[str]]:
    """(districts, states) where To-Let shows homes now: their places come first among equal
    matches ("kora" in Bengaluru means Koramangala before Koraput), and the order follows the
    homes as they spread across India (D-69). Kept for 5 minutes."""
    found = cache.get(HOME_REGIONS_CACHE)
    if found is None:
        rows = Listing.objects.for_seekers().values_list(
            "home__locality__district", "home__locality__state"
        )
        found = ({d for d, _s in rows if d}, {s for _d, s in rows if s})
        cache.set(HOME_REGIONS_CACHE, found, HOME_REGIONS_SECONDS)
    return found


class LocalityGeocoder:
    """Matches every typed word against the start of a word in a locality's name, Kannada name,
    slug or aliases, in any order: "hsr sec 2", "2nd sector", "ಸೆಕ್ಟರ್ ೨" all find HSR Layout
    Sector 2. Digits alone are a PIN code, or its start: "5600" lists areas of 5600xx (D-68).
    Among equal matches the big places come first (a city, a town, a suburb, then a village).
    All of India's places (D-69): the database finds the candidates."""

    def search(self, text: str, *, limit: int = 5) -> list[Place]:
        query = words(text)
        if not query or limit < 1:
            return []
        pin = query[0] if len(query) == 1 and query[0].isdigit() else ""
        ranked = []
        districts, states = home_regions()
        localities = Locality.objects.filter(is_active=True).select_related("parent")
        if pin:
            localities = localities.filter(pincode__startswith=pin[:6])
        else:
            # Each typed word starts a word of the place (any order): found by the database
            # among all of India's places (D-69), then ranked here.
            for word in query:
                localities = localities.filter(search_text__contains=f" {word}")
        rank = Case(
            *[When(kind=kind, then=Value(order)) for kind, order in KIND_ORDER.items()],
            default=Value(2),
            output_field=IntegerField(),
        )
        shortlist = localities.annotate(kind_rank=rank).order_by("kind_rank", Length("name"), "pk")
        for locality in shortlist[:CANDIDATES]:
            score = (0, 0) if pin else _score(query, locality)
            if score is not None:
                # A whole city first ("bom": Mumbai), then the places where To-Let has homes,
                # then the big kinds before the small (D-69).
                city = 0 if locality.kind == "city" else 1
                region = (
                    0 if locality.district in districts else 1 if locality.state in states else 2
                )
                kind = KIND_ORDER.get(locality.kind, 1)
                ranked.append(
                    (score, city, region, kind, len(locality.name), locality.name, locality.pk,
                     locality)
                )  # fmt: skip
        ranked.sort(key=lambda row: row[:7])
        return [_place(row[-1]) for row in ranked[:limit]]


def get_geocoder() -> Geocoder:
    return LocalityGeocoder()


def words(text: str) -> list[str]:
    """Lower-case words without punctuation; any script's digits become 0-9 ("೨" -> "2")."""
    text = unicodedata.normalize("NFKC", text or "").translate(_INVISIBLE).casefold()
    kept = []
    for char in text:
        if char.isdecimal():
            kept.append(str(unicodedata.decimal(char)))
        elif unicodedata.category(char)[0] in "LMN":  # letters, vowel signs, numbers
            kept.append(char)
        else:
            kept.append(" ")
    return "".join(kept).split()


def _score(query: list[str], locality: Locality) -> tuple[int, int] | None:
    """(0, 0) = exact name; (1, extra words) = every typed word starts a different word."""
    best = None
    for candidate in (locality.name, locality.name_kn, locality.slug, *locality.aliases):
        if not candidate:
            continue
        names = words(candidate)
        if names == query:
            return (0, 0)
        if _all_start_words(query, names):
            score = (1, len(names) - len(query))
            best = score if best is None else min(best, score)
    return best


def _all_start_words(query: list[str], names: list[str]) -> bool:
    free = list(names)
    for typed in sorted(query, key=len, reverse=True):  # longest first: fewer false pairings
        match = next((name for name in free if name.startswith(typed)), None)
        if match is None:
            return False
        free.remove(match)
    return True


def _place(locality: Locality) -> Place:
    return Place(
        slug=locality.slug,
        name=locality.name,
        parent_name=locality.parent.name if locality.parent else None,
        point=locality.centre(),
        boundary=locality.boundary,
        name_kn=locality.name_kn,
        pincode=locality.pincode,
        district=locality.district,
        state=locality.state,
    )
