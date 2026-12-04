"""What is around a home and around an area, in the pages' own words (Session 021, D-52).

The places are OpenStreetMap's (apps/geo/places.py: metro stations, bus stops, hospitals,
schools, shops, parks, PGs), shipped as a file and read without a query. They are public facts
about the neighbourhood, NOT homes on To-Let: no rent, nothing about a free room, and we have
not checked them. Every page that shows them says so and carries OpenStreetMap's credit.

A home's page measures from the home's masked point only (the middle of its ~500 m cell,
ADR-0005), so the list says "about 400 m" and is the same for every home of that cell.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.utils.safestring import SafeString

from apps.core.icons import svg
from apps.core.words import t
from apps.geo import places
from apps.listings.models import Home, Locality

# The pilot area (D-16): the pages' words name it ("Find a home in HSR Layout").
PILOT_AREA = "hsr-layout"
# One icon per kind of place (simplicity standard §4: one icon = one meaning).
KIND_ICONS = {
    "metro": "train",
    "bus": "directions_bus",
    "hospital": "local_hospital",
    "clinic": "stethoscope",
    "pharmacy": "local_pharmacy",
    "school": "school",
    "college": "local_library",
    "grocery": "shopping_cart",
    "park": "park",
    "bank": "account_balance",
    "food": "restaurant",
    "gym": "fitness_center",
    "stay": "hotel",
}
FIRST_NAMES = 8  # a kind's list shows this many names; the rest opens with "{n} more"
TILE_NAMES = 3  # the start page's tiles name this many


@dataclass(frozen=True)
class NearRow:
    icon: str
    kind: str  # "Metro station"
    name: str
    distance: str  # "about 400 m"

    @property
    def svg(self) -> SafeString:
        return svg(self.icon)


@dataclass(frozen=True)
class KindGroup:
    kind: str
    icon: str
    title: str  # "Bus stops"
    count: int
    first: list[str]
    rest: list[str]
    more: str  # "22 more", or "" when nothing is folded away

    @property
    def svg(self) -> SafeString:
        return svg(self.icon)


def distance_words(distance_m: int, lang: str) -> str:
    unit, number = places.round_distance(distance_m)
    return t("place.about_km" if unit == "km" else "place.about_m", lang, n=number)


def near_home(home: Home, lang: str) -> list[NearRow]:
    """The nearest place of each everyday kind, from the home's PUBLIC point (never the pin)."""
    point = home.public_point
    if point is None:
        return []
    return [
        NearRow(
            icon=KIND_ICONS[place.kind],
            kind=t(f"place.near.{place.kind}", lang),
            name=place.label(lang),
            distance=distance_words(distance, lang),
        )
        for place, distance in places.nearest(point.x, point.y)
    ]


def _names(found: list[places.Place], lang: str) -> list[str]:
    """A to Z, each name once: a chain with 3 branches in the area reads "More (3)"."""
    counts: dict[str, int] = {}
    for place in found:
        label = place.label(lang)
        counts[label] = counts.get(label, 0) + 1
    return [
        f"{label} ({n})" if n > 1 else label
        for label, n in sorted(counts.items(), key=lambda item: item[0].casefold())
    ]


def groups(slugs: set[str] | None, lang: str, first: int = FIRST_NAMES) -> list[KindGroup]:
    """The places of an area by kind, for the area page and the start page's tiles."""
    result = []
    for kind, found in places.in_area(slugs).items():
        names = _names(found, lang)
        rest = names[first:]
        result.append(
            KindGroup(
                kind=kind,
                icon=KIND_ICONS[kind],
                title=t(f"place.kind.{kind}", lang),
                count=len(found),
                first=names[:first],
                rest=rest,
                more=t("seeker.around.more", lang, n=len(rest)) if rest else "",
            )
        )
    return result


def area_slugs(area: Locality) -> set[str]:
    """The area's own slug and its parts' (a layout holds its sectors' places too)."""
    return {area.slug, *area.children.filter(is_active=True).values_list("slug", flat=True)}


def pilot_area() -> Locality | None:
    return Locality.objects.filter(slug=PILOT_AREA, is_active=True).first()
