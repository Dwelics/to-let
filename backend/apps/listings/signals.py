"""Signals other apps listen to, so the lifecycle doesn't import them.

listing_closed: sent when a listing is rejected or removed (apps/listings/lifecycle.py), with
`listing`, `reason` (a StateReason) and `by` (the user, or None for the system). The posting
app (ADR-0011 D-65) gives its poster a strike when a posted home turns out to be fake.

listing_approved: sent when a listing is shown to seekers (approved), with `listing` and `by`.
The posting app (ADR-0011 D-66) rewards the person who shared a home, whether the automatic
checks showed it or a reviewer did.

Both are sent inside the lifecycle's transaction: a receiver's failure undoes the change.
"""

from django.dispatch import Signal

listing_closed = Signal()
listing_approved = Signal()
