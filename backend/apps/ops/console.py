"""Admin building blocks for the ops console (ADR-0006). Used by the admin classes of the
listings and accounts apps.

- SensitiveFieldsMixin: phones, addresses and the exact pin are hidden on edit pages until a
  staff member with the right permission clicks "Show" (one record at a time). Every "Show",
  and every refused one, writes an AuditLog row: who, what, when — never the value.
- ListingConsoleMixin: the review panel on a listing page (lifecycle buttons, checks,
  verification), and logged links to originals and To-Let board photos.
- AppSessionsMixin: a user's app logins, and a button that ends them all.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar

from django.contrib import admin, messages
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from apps.accounts.models import AppSession, RevokeReason
from apps.core import audit
from apps.core.phone import mask_phone
from apps.listings.lifecycle import TransitionError
from apps.listings.models import Listing
from apps.media import pipeline
from apps.media.completeness import missing_media
from apps.media.models import ListingMedia, MediaKind
from apps.ops import review
from apps.ops.checks import DUPLICATE_RADIUS_M, possible_duplicate_homes
from apps.ops.verification import VerificationError

REVEAL = "reveal"  # the query parameter: ?reveal=phone


# --- Hidden personal data ---------------------------------------------------------------------


@dataclass(frozen=True)
class Sensitive:
    permission: str
    mask: Callable[[object], str]  # (the object) -> what to show instead of the value


def masked_phone(obj) -> str:
    return mask_phone(obj.phone) if obj.phone else "not set"


def masked_address(obj) -> str:
    return f"hidden ({len(obj.address)} characters)" if obj.address else "not set"


def masked_location(obj) -> str:
    if obj.location is None:
        return "not set"
    point = obj.public_point
    return f"hidden (public area: {point.y:.5f}, {point.x:.5f})" if point else "hidden"


class SensitiveFieldsMixin:
    """`sensitive_fields = {"phone": Sensitive("listings.view_lister_phone", masked_phone)}`."""

    sensitive_fields: ClassVar[dict[str, Sensitive]] = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.sensitive_fields:
            setattr(self, f"{name}_hidden", self._hidden_display(name))

    def _hidden_display(self, name: str):
        label = self.model._meta.get_field(name).verbose_name

        @admin.display(description=label)
        def display(obj) -> str:
            masked = self.sensitive_fields[name].mask(obj)
            return format_html('{} · <a href="?{}={}">Show</a>', masked, REVEAL, name)

        return display

    def _requested(self, request) -> set[str]:
        return {
            name for name in request.GET.get(REVEAL, "").split(",") if name in self.sensitive_fields
        }

    def _hidden(self, request, obj) -> set[str]:
        if obj is None:  # an add form: nothing to reveal yet, staff type the new values
            return set()
        shown = {
            name
            for name in self._requested(request)
            if request.user.has_perm(self.sensitive_fields[name].permission)
        }
        return set(self.sensitive_fields) - shown

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        return fields + [f"{name}_hidden" for name in sorted(self._hidden(request, obj))]

    def get_fieldsets(self, request, obj=None):
        hidden = self._hidden(request, obj)
        fieldsets = super().get_fieldsets(request, obj)
        if not hidden:
            return fieldsets
        swapped = []
        for title, options in fieldsets:
            fields: list = []
            for name in options.get("fields", ()):
                name = f"{name}_hidden" if name in hidden else name
                if name not in fields:
                    fields.append(name)
            swapped.append((title, {**options, "fields": fields}))
        return swapped

    def change_view(self, request, object_id, form_url="", extra_context=None):
        requested = self._requested(request)
        if request.method == "GET" and requested:
            obj = self.get_object(request, unquote(object_id))
            if obj is not None and self.has_view_permission(request, obj):
                self._log_reveal(request, obj, requested)
        return super().change_view(request, object_id, form_url, extra_context)

    def _log_reveal(self, request, obj, requested: set[str]) -> None:
        user = request.user
        allowed = sorted(n for n in requested if user.has_perm(self.sensitive_fields[n].permission))
        refused = sorted(requested - set(allowed))
        if allowed:
            audit.record(actor=user, action="pii.view", target=obj, changes={"fields": allowed})
        if refused:
            audit.record(
                actor=user, action="pii.view_refused", target=obj, changes={"fields": refused}
            )
            messages.error(request, f"Your staff role can't see: {', '.join(refused)}.")


# --- The listing page: review panel + private media -------------------------------------------


class ListingConsoleMixin:
    change_form_template = "ops/listing_change_form.html"

    def get_urls(self):
        info = self.opts.app_label, self.opts.model_name
        extra = [
            path(
                "<path:object_id>/action/<str:action>/",
                self.admin_site.admin_view(self.action_view),
                name="{}_{}_action".format(*info),
            ),
            path(
                "<path:object_id>/media/<str:media_id>/<str:what>/",
                self.admin_site.admin_view(self.media_view),
                name="{}_{}_media".format(*info),
            ),
        ]
        return extra + super().get_urls()

    def change_view(self, request, object_id, form_url="", extra_context=None):
        listing = self.get_object(request, unquote(object_id))
        if listing is not None and self.has_view_permission(request, listing):
            extra_context = {**(extra_context or {}), "review": review_context(request, listing)}
        return super().change_view(request, object_id, form_url, extra_context)

    def action_view(self, request, object_id, action):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        listing = self._listing_or_403(request, object_id)
        try:
            form = review.bind(action, request.user, request.POST)
        except KeyError:
            raise Http404("No such action.") from None
        if not form.is_valid():
            errors = "; ".join(f"{k}: {' '.join(v)}" for k, v in form.errors.items())
            self.message_user(request, f"Not done. {errors}", messages.ERROR)
        else:
            try:
                review.perform(action, listing, request.user, form.cleaned_data)
            except (TransitionError, VerificationError) as error:
                self.message_user(request, f"Not done. {error}", messages.ERROR)
            else:
                self.message_user(request, f"Done: {action.replace('_', ' ')}.", messages.SUCCESS)
        return redirect(reverse("admin:listings_listing_change", args=[listing.pk]))

    def media_view(self, request, object_id, media_id, what):
        """Log the view, then send the browser to a short-lived storage link."""
        listing = self._listing_or_403(request, object_id)
        media = get_object_or_404(ListingMedia, listing=listing, public_id=media_id)
        return HttpResponseRedirect(open_private_media(request.user, listing, media, what))

    def _listing_or_403(self, request, object_id) -> Listing:
        listing = self.get_object(request, unquote(object_id))
        if listing is None or not self.has_view_permission(request, listing):
            raise PermissionDenied
        return listing


# The files only staff with the right role may open, each opening logged.
# "voice": our teammate's voice note or the reviewer's spoken note (P3-I17).
PRIVATE_COPIES = {
    "board": (MediaKind.BOARD_PHOTO,),
    "voice": (MediaKind.VOICE_NOTE, MediaKind.REVIEW_NOTE),
}


def open_private_media(user, listing: Listing, media: ListingMedia, what: str) -> str:
    """Log the view and return a short-lived storage link. `what`: the original, the board
    photo, or the voice note our reviewers listen to (P3-I14). The back office's link and the
    simple review screen (P3-I11) both come here, so the rules and the audit are the same.
    Raises Http404 (wrong kind) or PermissionDenied (role; the refusal is logged too)."""
    if what not in ("original", *PRIVATE_COPIES) or media.kind not in PRIVATE_COPIES.get(
        what, (media.kind,)
    ):
        raise Http404("No such file.")
    if not user.has_perm("media.view_private_media"):
        audit.record(actor=user, action=f"media.view_{what}_refused", target=media)
        raise PermissionDenied
    audit.record(
        actor=user,
        action=f"media.view_{what}",
        target=media,
        changes={"listing": listing.public_id},
    )
    copy = {"board": "display", "voice": "voice"}.get(what)
    return (copy and pipeline.view_urls(media).get(copy)) or pipeline.original_url(media)


def review_context(request, listing: Listing) -> dict:
    """What the review panel shows (templates/ops/review_panel.html)."""
    user = request.user
    duplicates = [
        (home, round(home.distance.m)) for home in possible_duplicate_homes(listing.home)[:5]
    ]
    confirmed = listing.last_confirmed_at
    return {
        "buttons": review.buttons(listing, user),
        "verify_form": review.VerifyForm(prefix="verify")
        if review.can_verify(listing, user)
        else None,
        "missing": missing_media(listing),
        "has_pin": listing.home.location is not None,
        "confirmed_days": (timezone.now() - confirmed).days if confirmed else None,
        "duplicates": duplicates,
        "duplicate_radius_m": DUPLICATE_RADIUS_M,
        "verifications": listing.verifications.select_related("checked_by").order_by(
            "-checked_at", "-pk"
        )[:10],
    }


# --- A user's app logins -----------------------------------------------------------------------


class AppSessionInline(admin.TabularInline):
    """Read-only: tokens are never shown (only their hashes are stored)."""

    model = AppSession
    extra = 0
    can_delete = False
    fields = (
        "public_id",
        "created_at",
        "refreshed_at",
        "refresh_expires_at",
        "revoked_at",
        "revoke_reason",
    )
    readonly_fields = fields
    ordering = ("-created_at",)

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False


class AppSessionsMixin:
    change_form_template = "ops/user_change_form.html"

    def get_urls(self):
        info = self.opts.app_label, self.opts.model_name
        extra = [
            path(
                "<path:object_id>/end-app-sessions/",
                self.admin_site.admin_view(self.end_sessions_view),
                name="{}_{}_end_sessions".format(*info),
            )
        ]
        return extra + super().get_urls()

    def end_sessions_view(self, request, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        person = self.get_object(request, unquote(object_id))
        if person is None or not request.user.has_perm("accounts.manage_app_sessions"):
            raise PermissionDenied
        now = timezone.now()
        active = list(person.app_sessions.filter(revoked_at__isnull=True))
        for session in active:
            session.revoke(RevokeReason.STAFF, when=now)
        audit.record(
            actor=request.user,
            action="user.end_app_sessions",
            target=person,
            changes={"sessions": len(active)},
        )
        self.message_user(request, f"Ended {len(active)} app login(s).", messages.SUCCESS)
        return redirect(reverse("admin:accounts_user_change", args=[person.pk]))
