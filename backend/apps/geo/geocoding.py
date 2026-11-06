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

from apps.listings.models import Locality

# Zero-width (non-)joiners: Kannada spellings with and without them are the same word.
_INVISIBLE = dict.fromkeys(map(ord, "‌‍"))


@dataclass(frozen=True)
class Place:
    slug: str
    name: str
    parent_name: str | None
    point: Point | None  # a public point inside the area (for "near here" searches)
    boundary: MultiPolygon | None


class Geocoder(Protocol):
    def search(self, text: str, *, limit: int = 5) -> list[Place]:
        """Places matching what a person typed, best first."""
        ...


class LocalityGeocoder:
    """Matches every typed word against the start of a word in a locality's name, slug or
    aliases, in any order: "hsr sec 2", "2nd sector", "ಸೆಕ್ಟರ್ ೨" all find HSR Layout Sector 2."""

    def search(self, text: str, *, limit: int = 5) -> list[Place]:
        query = words(text)
        if not query or limit < 1:
            return []
        ranked = []
        for locality in Locality.objects.filter(is_active=True).select_related("parent"):
            score = _score(query, locality)
            if score is not None:
                ranked.append((score, len(locality.name), locality.name, locality.pk, locality))
        ranked.sort(key=lambda row: row[:4])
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
    for candidate in (locality.name, locality.slug, *locality.aliases):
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
    boundary = locality.boundary
    point = boundary.point_on_surface if boundary is not None else None
    return Place(
        slug=locality.slug,
        name=locality.name,
        parent_name=locality.parent.name if locality.parent else None,
        point=point,
        boundary=boundary,
    )
