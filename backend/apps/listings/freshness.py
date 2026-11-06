"""The freshness numbers (docs/lifecycle-v1.md §5). All are estimates [E]: tune them with pilot
data (P6-V01) by changing this file and the spec together.

No model imports here, so both models.py (search query) and lifecycle.py (rules) can use it.
"""

from __future__ import annotations

from datetime import timedelta

# A confirmation keeps a listing in search (and counting as a VAL) for this long.
CONFIRMATION_VALID = timedelta(days=7)
# Without a confirmation for this long, a listing expires (unpublished).
EXPIRE_AFTER = timedelta(days=21)
# An expired listing comes back with one owner tap within this window; after it, re-review.
REACTIVATE_WITHOUT_REVIEW = timedelta(days=30)
# This many different seekers saying "already rented" within the window pause the listing.
RENTED_REPORTS_TO_PAUSE = 2
RENTED_REPORTS_WINDOW = timedelta(hours=72)
