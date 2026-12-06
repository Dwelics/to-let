"""The place box on Find a home and Post a home (D-68): Bengaluru's areas, Urban and Rural.

    /areas/?q=kora&lang=en        what to suggest while a person types: places anywhere in
                                  India (D-69), or a PIN code
    /areas/here/?lat=…&lng=…      the area of a point the person's phone gave ("Near me",
                                  "I am at the home"); the point is used for the answer only

JSON for our own small script (static/seeker/area-pick.js). Our own data only
(apps/geo/areas.py, OpenStreetMap): nothing is sent to anyone else and nothing is kept.
"""

from __future__ import annotations

from django.contrib.gis.geos import Point
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_safe

from apps.core.words import DEFAULT_LANGUAGE, LANGUAGES, t
from apps.geo.geocoding import get_geocoder, words
from apps.geo.localities import locality_for_point
from apps.listings.models import Locality
from apps.seeker.search import pincode_or_none

SUGGESTIONS = 8  # [E] fits a phone's screen above its keyboard


def _lang(request: HttpRequest) -> str:
    asked = request.GET.get("lang")
    return asked if asked in LANGUAGES else DEFAULT_LANGUAGE


def area_item(locality, lang: str) -> dict:
    """One suggestion: the name in the page's language; under it the PIN code, the district or
    the state (which Rampur, D-69), and the name in the other language."""
    name = locality.name_kn if lang == "kn" and locality.name_kn else locality.name
    other = locality.name if name != locality.name else locality.name_kn
    where = locality.district or locality.state
    return {
        "slug": locality.slug,
        "label": name,
        "sub": " · ".join(part for part in (locality.pincode, where, other) if part),
        "pincode": locality.pincode,
    }


def pin_count(pin: str) -> int:
    return Locality.objects.filter(is_active=True, pincode=pin).count()


@require_safe
def suggest(request: HttpRequest) -> JsonResponse:
    lang = _lang(request)
    typed = request.GET.get("q", "")[:60]
    found = get_geocoder().search(typed, limit=SUGGESTIONS)
    items = []
    query = words(typed)
    pin = pincode_or_none(typed) if len(query) == 1 else None
    if pin:
        # Any PIN code in India (D-69): its homes, or "none yet" with "tell me when one comes".
        n = pin_count(pin)
        if n == 1:
            sub = t("area.pin_area_one", lang)
        elif n:
            sub = t("area.pin_areas", lang, n=n)
        else:
            sub = t("area.pin_search", lang)
        items.append({"pin": pin, "label": t("area.pin", lang, pin=pin), "sub": sub})
    items += [area_item(place, lang) for place in found]
    response = JsonResponse({"areas": items})
    response["Cache-Control"] = "public, max-age=600"  # the areas change rarely
    return response


@require_safe
def here(request: HttpRequest) -> JsonResponse:
    lang = _lang(request)
    try:
        lat, lng = float(request.GET.get("lat", "")), float(request.GET.get("lng", ""))
    except ValueError:
        return JsonResponse({"error": "bad_point"}, status=400)
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return JsonResponse({"error": "bad_point"}, status=400)
    locality = locality_for_point(Point(lng, lat, srid=4326))
    if locality is None:
        response = JsonResponse({"outside": True, "words": t("post.error.out_of_area", lang)})
    else:
        response = JsonResponse(area_item(locality, lang))
    response["Cache-Control"] = "no-store"  # a person's own place
    return response
