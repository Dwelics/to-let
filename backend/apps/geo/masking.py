"""Location masking: the public sees a grid cell, never the exact map pin (ADR-0005).

`Home.location` is the exact pin (SENSITIVE, staff only). PostgreSQL computes
`Home.public_point` from it, as a stored generated column (migration listings/0003):

    public_point = the centre of the CELL_DEGREES x CELL_DEGREES grid cell that holds the pin

Why this shape:
- **Nothing to undo.** Every pin in a cell gets the same public point, so the public data says
  only "somewhere in this ~500 m square". There is no secret key that could leak and reveal
  the pins (a secret random offset would be undone by its key).
- **Deterministic.** The same pin always gives the same point, so repeating or averaging
  queries learns nothing; a duplicate or corrected pin in the same cell gives the same point.
- **Always right.** The database computes it on every INSERT and UPDATE (raw SQL included) and
  refuses direct writes, so no code path can forget it or store the exact pin by mistake.

Public search must filter, sort and measure distance on `public_point` only (apps/geo/queries.py).
A distance filter on the exact point lets an attacker find a home by asking "is it within X m
of here?" from many places ("oracle trilateration", KU Leuven, USENIX Security 2024).
"""

from __future__ import annotations

from django.contrib.gis.db.models import PointField
from django.db.models import F, Func

# Grid cell size in degrees [E]: 0.0045 deg = about 500 m north-south. East-west it is
# 500 m x cos(latitude): about 488 m in Bengaluru. Plan §9.10 asks for "about 300-500 m" [E].
# DIGIPIN cells don't fit: its levels are about 1 km and about 250 m (ADR-0005 §3).
# Changing this needs a migration that drops and re-adds Home.public_point, because Django
# refuses to alter a generated column ("Modifying GeneratedFields is not supported").
CELL_DEGREES = 0.0045

# Every pin is at most this far from its public point: half the cell's diagonal, rounded up,
# for every latitude in India (6-37 N; tested). Public pages draw a circle of this radius.
PUBLIC_RADIUS_M = 360

_HALF = CELL_DEGREES / 2


def cell_centre(longitude: float, latitude: float) -> tuple[float, float]:
    """The public (longitude, latitude) for an exact pin.

    The same arithmetic as PostGIS ST_SnapToGrid with its origin moved by half a cell:
    rint((x - origin) / size) * size + origin (Python's round() also rounds halves to even).
    The database is the source of truth; tests check that both agree.
    """
    return (
        round((longitude - _HALF) / CELL_DEGREES) * CELL_DEGREES + _HALF,
        round((latitude - _HALF) / CELL_DEGREES) * CELL_DEGREES + _HALF,
    )


def masked_point(field: str = "location") -> Func:
    """The SQL of the generated column `Home.public_point` (literal numbers, so a changed grid
    shows up as a migration change instead of silently differing from the database)."""
    return Func(
        F(field),
        template=(
            f"ST_SnapToGrid((%(expressions)s)::geometry, {_HALF!r}, {_HALF!r}, "
            f"{CELL_DEGREES!r}, {CELL_DEGREES!r})::geography"
        ),
        output_field=PointField(geography=True, srid=4326),
    )
