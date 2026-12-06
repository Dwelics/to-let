"""Amounts to tap on Post a home (D-67): nobody has to type the rent or the deposit.

- The rent (or the lease amount) people usually ask for a home of that size: the middle amount
  of the homes shown on To-Let now, of the same size in the same area, when there are at least
  ENOUGH of them; else across all areas; else our estimate for HSR Layout [E]. Five amounts
  around it, rounded the way owners say them.
- The deposit as months of the rent (Bengaluru asks 2 to 10 months; plan §1): the page works the
  amounts out from the rent tapped or typed.

Only public facts of shown homes are read (rent, lease, size, area): no person, no number.
"""

from __future__ import annotations

from collections import defaultdict
from statistics import median

from apps.listings.models import Bhk, Listing, ListingType

ENOUGH = 3
# Our estimates for HSR Layout, December 2026 [E]: the middle of what owners ask, a month
# (rent) or once (lease, bhogya). Replaced by the real middle as homes come (above).
USUAL = {
    ListingType.RENT: {
        Bhk.RK1: 11_000,
        Bhk.BHK1: 17_000,
        Bhk.BHK2: 27_000,
        Bhk.BHK3: 42_000,
        Bhk.BHK4_PLUS: 65_000,
    },
    ListingType.LEASE: {
        Bhk.RK1: 4_00_000,
        Bhk.BHK1: 7_00_000,
        Bhk.BHK2: 14_00_000,
        Bhk.BHK3: 25_00_000,
        Bhk.BHK4_PLUS: 40_00_000,
    },
    # A price (D-68) [E]: Bengaluru, December 2026.
    ListingType.SALE: {
        Bhk.RK1: 25_00_000,
        Bhk.BHK1: 45_00_000,
        Bhk.BHK2: 80_00_000,
        Bhk.BHK3: 1_30_00_000,
        Bhk.BHK4_PLUS: 2_50_00_000,
        Bhk.NONE: 60_00_000,
    },
}
AROUND = (0.8, 0.9, 1.0, 1.1, 1.25)  # the amounts to tap, as parts of the middle one
DEPOSIT_MONTHS = (2, 3, 5, 6, 10)


def rounded(amount: float, kind: str) -> int:
    """As owners say it: rent to the nearest ₹500 (₹1,000 from ₹20,000), a lease to ₹50,000."""
    if kind == ListingType.SALE.value:
        step = 5_00_000 if amount >= 1_00_00_000 else 1_00_000
    elif kind == ListingType.LEASE.value:
        step = 50_000
    elif amount >= 20_000:
        step = 1_000
    else:
        step = 500
    return max(step, round(amount / step) * step)


def amounts_around(middle: float, kind: str) -> list[int]:
    return sorted({rounded(middle * part, kind) for part in AROUND})


def hints() -> dict:
    """{"rent"|"lease": {"<area slug>" or "": {"<bhk>": [amounts]}}, "months": [...]}: "" is
    every area together (the phone's place, or an area with too few homes)."""
    found: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    rows = Listing.objects.for_seekers().values_list(
        "listing_type",
        "home__locality__slug",
        "home__bhk",
        "rent_amount",
        "lease_amount",
        "sale_amount",
    )
    for kind, area, bhk, rent, lease, sale in rows:
        amount = {ListingType.RENT.value: rent, ListingType.SALE.value: sale}.get(kind, lease)
        if amount and bhk:
            found[(kind, area or "", bhk)].append(amount)
            if area:
                found[(kind, "", bhk)].append(amount)
    result: dict = {"months": list(DEPOSIT_MONTHS)}
    for kind_choice, usual in USUAL.items():
        kind = str(kind_choice.value)  # plain strings: an enum member hashes by its name
        by_area: dict[str, dict[str, list[int]]] = {"": {}}
        for bhk_choice, estimate in usual.items():
            bhk = str(bhk_choice.value)
            amounts = found.get((kind, "", bhk), [])
            middle = median(amounts) if len(amounts) >= ENOUGH else estimate
            by_area[""][bhk] = amounts_around(middle, kind)
        for (found_kind, area, bhk), amounts in found.items():
            if found_kind == kind and area and len(amounts) >= ENOUGH:
                by_area.setdefault(area, {})[bhk] = amounts_around(median(amounts), kind)
        result[kind] = by_area
    return result
