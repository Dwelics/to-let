"""The review buttons on a listing's console page (ADR-0006 §2.3).

Every button calls apps/listings/lifecycle.py, which checks the state, the actor and the staff
role, and writes the history + audit log. This module only decides which buttons to show
(state + role) and turns the small forms into lifecycle calls.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from django import forms

from apps.accounts.models import User
from apps.listings import lifecycle
from apps.listings.models import (
    CLOSED_PUBLICATION_STATES,
    AvailabilityState,
    ConfirmationSource,
    Listing,
    StateReason,
)
from apps.ops import verification
from apps.ops.models import CHECK_LEVELS, DocumentType, VerificationResult

STAFF = lifecycle.Actor.STAFF


class NoteForm(forms.Form):
    note = forms.CharField(max_length=300, required=False, label="Note (optional)")


class ReasonForm(NoteForm):
    reason = forms.ChoiceField(choices=())

    def __init__(self, *args, reasons: list[str], **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].choices = [(r, StateReason(r).label) for r in reasons]
        self.order_fields(["reason", "note"])


def _staff_sources() -> list[tuple[str, str]]:
    allowed = lifecycle.SOURCES_BY_ACTOR[STAFF]
    return [(value, label) for value, label in ConfirmationSource.choices if value in allowed]


class ConfirmForm(NoteForm):
    source = forms.ChoiceField(choices=_staff_sources, label="Who confirmed")
    state = forms.ChoiceField(
        choices=[
            (AvailabilityState.AVAILABLE_NOW, "Available now"),
            (AvailabilityState.AVAILABLE_FROM, "Available from a date"),
            (AvailabilityState.OCCUPIED_UNTIL, "Occupied until a date"),
        ]
    )
    date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    field_order = ("source", "state", "date", "note")

    def clean(self):
        data = super().clean()
        if data.get("state") != AvailabilityState.AVAILABLE_NOW and not data.get("date"):
            self.add_error("date", "Give the date for this state.")
        return data


class SourceForm(NoteForm):
    source = forms.ChoiceField(choices=_staff_sources, label="Who said so")
    field_order = ("source", "note")


class VerifyForm(NoteForm):
    level = forms.ChoiceField(choices=CHECK_LEVELS)
    result = forms.ChoiceField(choices=VerificationResult.choices)
    document_type = forms.ChoiceField(
        choices=[("", "—"), *DocumentType.choices], required=False, label="Document (L2)"
    )
    document_last4 = forms.CharField(max_length=4, required=False, label="Last 4 of its number")
    field_order = ("level", "result", "document_type", "document_last4", "note")


@dataclass(frozen=True)
class Spec:
    label: str
    danger: bool
    form: Callable[..., forms.Form]
    call: Callable[[Listing, User, dict], object]
    reasons: Callable[[], frozenset[str]] | None = None  # reason-based actions only


def _confirm(listing: Listing, by: User, data: dict) -> object:
    state, date = data["state"], data.get("date")
    return lifecycle.confirm_availability(
        listing,
        by=by,
        source=data["source"],
        state=state,
        available_from=date if state == AvailabilityState.AVAILABLE_FROM else None,
        occupied_until=date if state == AvailabilityState.OCCUPIED_UNTIL else None,
        note=data["note"],
    )


ACTIONS: dict[str, Spec] = {
    "submit": Spec(
        "Send to review", False, NoteForm, lambda li, by, d: lifecycle.submit(li, by=by)
    ),
    "start_review": Spec(
        "Start review", False, NoteForm, lambda li, by, d: lifecycle.start_review(li, by=by)
    ),
    "approve": Spec(
        "Approve and publish",
        False,
        NoteForm,
        lambda li, by, d: lifecycle.approve(li, by=by, note=d["note"]),
    ),
    "request_correction": Spec(
        "Ask for a correction",
        False,
        ReasonForm,
        lambda li, by, d: lifecycle.request_correction(
            li, by=by, reason=d["reason"], note=d["note"]
        ),
        reasons=lambda: lifecycle.CORRECTION_REASONS,
    ),
    "reject": Spec(
        "Reject",
        True,
        ReasonForm,
        lambda li, by, d: lifecycle.reject(li, by=by, reason=d["reason"], note=d["note"]),
        reasons=lambda: lifecycle.REJECT_REASONS,
    ),
    "confirm_availability": Spec("Confirm availability", False, ConfirmForm, _confirm),
    "pause": Spec(
        "Pause",
        False,
        ReasonForm,
        lambda li, by, d: lifecycle.pause(li, by=by, reason=d["reason"], note=d["note"]),
        reasons=lambda: lifecycle.PAUSE_REASONS_BY_ACTOR[STAFF],
    ),
    "resume": Spec(
        "Resume", False, NoteForm, lambda li, by, d: lifecycle.resume(li, by=by, note=d["note"])
    ),
    "mark_rented": Spec(
        "Mark rented",
        False,
        SourceForm,
        lambda li, by, d: lifecycle.mark_rented(li, by=by, source=d["source"], note=d["note"]),
    ),
    "remove": Spec(
        "Remove",
        True,
        ReasonForm,
        lambda li, by, d: lifecycle.remove(li, by=by, reason=d["reason"], note=d["note"]),
        reasons=lambda: lifecycle.REMOVE_REASONS_BY_ACTOR[STAFF],
    ),
}


@dataclass(frozen=True)
class Button:
    name: str
    label: str
    danger: bool
    form: forms.Form


def allowed_reasons(name: str, user: User) -> list[str]:
    """The reasons this user may give for a reason-based action (role-dependent)."""
    return sorted(
        reason
        for reason in ACTIONS[name].reasons()
        if user.has_perm(lifecycle.staff_permission(name, reason) or "")
    )


def buttons(listing: Listing, user: User) -> list[Button]:
    """The lifecycle buttons this staff member may press on this listing, in a useful order."""
    if not (user.is_active and user.is_staff):
        return []
    found = []
    for name, spec in ACTIONS.items():
        rule = lifecycle.RULES[name]
        if listing.publication_state not in rule.from_states or STAFF not in rule.actors:
            continue
        if name == "resume" and listing.state_reason == StateReason.OWNER_REQUEST:
            continue  # the owner's pause ends with the owner's confirmation
        if spec.reasons is not None:
            reasons = allowed_reasons(name, user)
            if not reasons:
                continue
            form = spec.form(reasons=reasons, prefix=name)
        elif user.has_perm(lifecycle.staff_permission(name)):
            form = spec.form(prefix=name)
        else:
            continue
        found.append(Button(name, spec.label, spec.danger, form))
    return found


def can_verify(listing: Listing, user: User) -> bool:
    return (
        user.is_active
        and user.is_staff
        and user.has_perm(verification.PERMISSION)
        and listing.publication_state not in CLOSED_PUBLICATION_STATES
    )


def bind(name: str, user: User, data) -> forms.Form:
    """The submitted form for action `name` (KeyError for an unknown action)."""
    if name == "verify":
        return VerifyForm(data, prefix=name)
    spec = ACTIONS[name]
    if spec.reasons is not None:
        return spec.form(data, reasons=allowed_reasons(name, user), prefix=name)
    return spec.form(data, prefix=name)


def perform(name: str, listing: Listing, user: User, data: dict) -> object:
    """Run the action. Raises lifecycle.TransitionError or verification.VerificationError."""
    if name == "verify":
        return verification.record(listing, by=user, **data)
    return ACTIONS[name].call(listing, user, data)
