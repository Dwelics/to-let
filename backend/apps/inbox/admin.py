"""Back office (ops console) queues for what people send us (P4-I08, P4-I15).

- Reports to check: open first, the one due soonest on top, overdue ones marked. The three
  "Checked" actions close a report through apps/inbox/service.py: remove the home, or show it
  again when the report paused it, and write the audit.
- Owners to call: the newest requests to list a home. The number shows only with the
  "view_ownerlead_phone" permission (ops admins and the field team, who call back).
"""

from __future__ import annotations

from django.contrib import admin, messages
from django.utils import timezone
from django.utils.html import format_html

from apps.core import audit
from apps.core.phone import mask_phone
from apps.inbox import service
from apps.inbox.models import HomeToConfirm, LeadStatus, OwnerLead, Report, ReportOutcome
from apps.listings import lifecycle
from apps.listings.models import (
    AvailabilityState,
    ConfirmationSource,
    PublicationState,
    Source,
)
from apps.listings.owner_check import ASK_AFTER


class OpenFilter(admin.SimpleListFilter):
    title = "state"
    parameter_name = "open"

    def lookups(self, request, model_admin):
        return (("yes", "To check"), ("no", "Checked"))

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.filter(outcome="")
        if self.value() == "no":
            return queryset.exclude(outcome="")
        return queryset


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = ("public_id", "home", "reason", "created_at", "due", "paused_home", "outcome")
    list_filter = (OpenFilter, "reason", "outcome")
    search_fields = ("public_id", "listing__public_id")
    ordering = ("outcome", "due_at")
    list_select_related = ("listing",)
    actions = ("checked_removed", "checked_fixed", "checked_no_problem")
    readonly_fields = (
        "public_id",
        "home",
        "reason",
        "note",
        "reporter",
        "paused_home",
        "created_at",
        "due_at",
        "outcome",
        "handled_by",
        "handled_at",
    )
    fields = (*readonly_fields, "handling_note")

    def has_add_permission(self, request) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    @admin.display(description="Home")
    def home(self, obj: Report) -> str:
        return format_html('<a href="/homes/{0}/">{0}</a>', obj.listing.public_id)

    @admin.display(description="Due")
    def due(self, obj: Report) -> str:
        when = timezone.localtime(obj.due_at).strftime("%d %b %H:%M")
        if obj.overdue:
            return format_html('<strong style="color:#b3261e">{} (late)</strong>', when)
        return when

    def _close(self, request, queryset, outcome: str) -> None:
        done = 0
        for report in queryset.filter(outcome=""):
            try:
                service.close_report(report, by=request.user, outcome=outcome)
                done += 1
            except Exception as error:
                self.message_user(request, f"{report.public_id}: {error}", messages.ERROR)
        self.message_user(request, f"{done} report(s) closed.")

    @admin.action(description="Checked: remove the home", permissions=["change"])
    def checked_removed(self, request, queryset) -> None:
        self._close(request, queryset, ReportOutcome.REMOVED)

    @admin.action(description="Checked: the details are fixed", permissions=["change"])
    def checked_fixed(self, request, queryset) -> None:
        self._close(request, queryset, ReportOutcome.FIXED)

    @admin.action(description="Checked: no problem (show it again)", permissions=["change"])
    def checked_no_problem(self, request, queryset) -> None:
        self._close(request, queryset, ReportOutcome.NO_PROBLEM)


@admin.register(OwnerLead)
class OwnerLeadAdmin(admin.ModelAdmin):
    list_filter = ("status", "listing_type", "bhk")
    search_fields = ("public_id", "name")
    ordering = ("-created_at",)
    list_select_related = ("locality",)
    actions = ("mark_called", "mark_visited", "mark_no_answer", "mark_not_now")
    DETAILS = (
        "locality",
        "listing_type",
        "bhk",
        "language",
        "said_yes_at",
        "notice_version",
        "created_at",
        "handled_by",
    )

    def has_add_permission(self, request) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    # Decided per request (an admin object is shared by every request): the full number only
    # with the permission, else its last digits.
    @staticmethod
    def _number_field(request) -> str:
        may_see = request.user.has_perm("inbox.view_ownerlead_phone")
        return "full_number" if may_see else "masked_number"

    def get_list_display(self, request):
        number = self._number_field(request)
        return ("created_at", "name", number, "locality", "listing_type", "bhk", "status")

    def get_readonly_fields(self, request, obj=None):
        return ("public_id", "name", self._number_field(request), *self.DETAILS)

    def get_fields(self, request, obj=None):
        return (*self.get_readonly_fields(request, obj), "status", "staff_note")

    @admin.display(description="Number")
    def full_number(self, obj: OwnerLead) -> str:
        return obj.phone

    @admin.display(description="Number")
    def masked_number(self, obj: OwnerLead) -> str:
        return mask_phone(obj.phone)

    def save_model(self, request, obj, form, change) -> None:
        obj.handled_by = request.user
        super().save_model(request, obj, form, change)

    def _mark(self, request, queryset, status: str) -> None:
        count = queryset.update(status=status, handled_by=request.user)
        self.message_user(request, f"{count} request(s) updated.")

    @admin.action(description="Called: a visit is planned", permissions=["change"])
    def mark_called(self, request, queryset) -> None:
        self._mark(request, queryset, LeadStatus.CALLED)

    @admin.action(description="Visited: the home is on To-Let", permissions=["change"])
    def mark_visited(self, request, queryset) -> None:
        self._mark(request, queryset, LeadStatus.VISITED)

    @admin.action(description="No answer (try again)", permissions=["change"])
    def mark_no_answer(self, request, queryset) -> None:
        self._mark(request, queryset, LeadStatus.NO_ANSWER)

    @admin.action(description="Not interested now", permissions=["change"])
    def mark_not_now(self, request, queryset) -> None:
        self._mark(request, queryset, LeadStatus.NOT_NOW)


@admin.register(HomeToConfirm)
class HomeToConfirmAdmin(admin.ModelAdmin):
    """The daily phone round (P4-I06): oldest answer first; one tap records what the owner said,
    through the lifecycle (the same as the WhatsApp buttons, with "our team called" as source)."""

    list_display_links = None
    actions = ("still_free", "rented", "no_answer")
    list_select_related = ("home__locality", "lister")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(
                publication_state=PublicationState.PUBLISHED,
                last_confirmed_at__lt=timezone.now() - ASK_AFTER,
            )
            .exclude(source=Source.DEMO)
            .order_by("last_confirmed_at")
        )

    def get_list_display(self, request):
        number = "owner_number" if request.user.has_perm("listings.view_lister_phone") else "masked"
        return ("home", "area", "lister_role", "last_answer", number)

    def has_add_permission(self, request) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return obj is None and super().has_change_permission(request, obj)

    @admin.display(description="Home")
    def home(self, obj) -> str:
        return format_html('<a href="/homes/{0}/">{0}</a>', obj.public_id)

    @admin.display(description="Area")
    def area(self, obj) -> str:
        return obj.home.locality.name

    @admin.display(description='Last "still free"')
    def last_answer(self, obj) -> str:
        days = (timezone.now() - obj.last_confirmed_at).days
        return f"{days} days ago"

    @admin.display(description="Owner")
    def owner_number(self, obj) -> str:
        phone = obj.lister.phone if obj.lister else ""
        return format_html('<a href="tel:{0}">{0}</a>', phone) if phone else "-"

    @admin.display(description="Owner")
    def masked(self, obj) -> str:
        return mask_phone(obj.lister.phone) if obj.lister else "-"

    def _each(self, request, queryset, record) -> None:
        done = 0
        for listing in queryset:
            try:
                record(listing)
                done += 1
            except Exception as error:
                self.message_user(request, f"{listing.public_id}: {error}", messages.ERROR)
        self.message_user(request, f"{done} home(s) updated.")

    @admin.action(description="Owner said: still free", permissions=["change"])
    def still_free(self, request, queryset) -> None:
        self._each(
            request,
            queryset,
            lambda listing: lifecycle.confirm_availability(
                listing,
                by=request.user,
                source=ConfirmationSource.OWNER_CALL,
                state=AvailabilityState.AVAILABLE_NOW,
            ),
        )

    @admin.action(description="Owner said: rented", permissions=["change"])
    def rented(self, request, queryset) -> None:
        self._each(
            request,
            queryset,
            lambda listing: lifecycle.mark_rented(
                listing, by=request.user, source=ConfirmationSource.OWNER_CALL
            ),
        )

    @admin.action(description="No answer (try again tomorrow)", permissions=["change"])
    def no_answer(self, request, queryset) -> None:
        self._each(
            request,
            queryset,
            lambda listing: audit.record(
                actor=request.user, action="owner.no_answer", target=listing
            ),
        )
