"""lifecycle.py enforces the staff roles (P3-I07): every staff action needs its permission."""

from __future__ import annotations

import pytest

from apps.accounts.models import User
from apps.listings import lifecycle
from apps.listings.lifecycle import TransitionError
from apps.listings.models import ConfirmationSource, PublicationState, StateReason
from apps.listings.tests.factories import make_listing_in
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN, REVIEWER
from apps.ops.tests.factories import make_staff

pytestmark = pytest.mark.django_db

P, R, S = PublicationState, StateReason, ConfirmationSource

# (action, from state, kwargs)
CASES = {
    "submit": (P.DRAFT, {}),
    "start_review": (P.SUBMITTED, {}),
    "approve": (P.IN_REVIEW, {}),
    "request_correction": (P.IN_REVIEW, {"reason": R.MISSING_DETAILS}),
    "reject": (P.IN_REVIEW, {"reason": R.BAIT_OR_FAKE}),
    "confirm_availability": (P.PUBLISHED, {"source": S.OWNER_CALL, "state": "available_now"}),
    "mark_rented": (P.PUBLISHED, {"source": S.OWNER_CALL}),
    "pause_owner": (P.PUBLISHED, {"reason": R.OWNER_REQUEST}),
    "pause_hold": (P.PUBLISHED, {"reason": R.OPS_HOLD}),
    "resume": (P.PAUSED, {}),
    "remove_withdrew": (P.PUBLISHED, {"reason": R.OWNER_WITHDREW}),
    "remove_fraud": (P.PUBLISHED, {"reason": R.FRAUD}),
}
ALLOWED = {
    FIELD_TEAM: {
        "submit",
        "confirm_availability",
        "mark_rented",
        "pause_owner",
        "remove_withdrew",
    },
    REVIEWER: {
        "start_review",
        "approve",
        "request_correction",
        "reject",
        "confirm_availability",
        "mark_rented",
        "pause_owner",
        "pause_hold",
        "resume",
        "remove_withdrew",
    },
    OPS_ADMIN: set(CASES),
}


def run(case: str, listing, by):
    function = getattr(
        lifecycle, case.split("_")[0] if case.startswith(("pause_", "remove_")) else case
    )
    return function(listing, by=by, **CASES[case][1])


def fresh(case: str):
    state = CASES[case][0]
    fields = {"state_reason": R.OPS_HOLD} if state == P.PAUSED else {}
    return make_listing_in(state, **fields)


@pytest.mark.parametrize("role", [FIELD_TEAM, REVIEWER, OPS_ADMIN])
@pytest.mark.parametrize("case", list(CASES))
def test_each_role_may_do_exactly_its_actions(role, case):
    listing = fresh(case)
    staff = make_staff(role)

    if case in ALLOWED[role]:
        run(case, listing, staff)
    else:
        with pytest.raises(TransitionError) as error:
            run(case, listing, staff)
        assert error.value.code == "no_role"
        listing.refresh_from_db()
        assert listing.publication_state == CASES[case][0]  # nothing changed


@pytest.mark.parametrize("case", list(CASES))
def test_staff_without_a_role_can_do_nothing(case):
    with pytest.raises(TransitionError) as error:
        run(case, fresh(case), make_staff())

    assert error.value.code == "no_role"


@pytest.mark.parametrize("case", list(CASES))
def test_a_superuser_needs_no_group(case):
    run(case, fresh(case), make_staff(is_superuser=True))


def test_the_role_check_comes_after_the_actor_check():
    """A non-staff stranger still gets "not_allowed", not "no_role"."""
    stranger = User.objects.create_user(username="stranger")

    with pytest.raises(TransitionError) as error:
        lifecycle.submit(make_listing_in(P.DRAFT), by=stranger)

    assert error.value.code == "not_allowed"


def test_the_permission_names_for_owner_wishes():
    assert lifecycle.staff_permission("pause", R.OWNER_REQUEST) == "listings.update_availability"
    assert lifecycle.staff_permission("remove", R.OWNER_WITHDREW) == "listings.update_availability"
    assert lifecycle.staff_permission("pause", R.OPS_HOLD) == "listings.hold_listing"
    assert lifecycle.staff_permission("remove", R.FRAUD) == "listings.remove_listing"
    assert lifecycle.staff_permission("expire") is None  # system only
