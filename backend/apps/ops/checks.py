"""Review signals for staff (never shown to the public).

`possible_duplicate_homes`: another home within DUPLICATE_RADIUS_M of the exact pin, with the
same BHK and not on a different known floor — often the same home captured twice. It uses the
exact pins but shows only distances, never coordinates. A signal for review, never proof.
"""

from __future__ import annotations

from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.measure import D
from django.db.models import Q, QuerySet

from apps.listings.models import Home

# [E]: a phone's GPS is often off by 5-15 m in a dense layout.
DUPLICATE_RADIUS_M = 15


def possible_duplicate_homes(home: Home) -> QuerySet[Home]:
    """Other homes that may be this one, nearest first, with `distance` (a Distance)."""
    if home.location is None:
        return Home.objects.none()
    homes = Home.objects.filter(
        location__dwithin=(home.location, D(m=DUPLICATE_RADIUS_M)), bhk=home.bhk
    ).exclude(pk=home.pk)
    if home.floor_number is not None:
        # Portions of one house share a pin: a different known floor is a different home.
        homes = homes.filter(Q(floor_number=home.floor_number) | Q(floor_number__isnull=True))
    return (
        homes.annotate(distance=Distance("location", home.location))
        .select_related("locality")
        .order_by("distance", "pk")
    )
