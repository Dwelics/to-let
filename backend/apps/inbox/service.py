"""Filing and closing reports (P4-I08), and owners' call requests (P4-I15). Every change of a
home's state goes through apps/listings/lifecycle.py; every step is audited (no phone numbers
in the audit, only ids)."""

from __future__ import annotations

import hashlib
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from apps.core import audit
from apps.inbox.models import (
    DUE_DEFAULT,
    DUE_WITHIN,
    LeadStatus,
    OwnerLead,
    Report,
    ReportOutcome,
    ReportReason,
)
from apps.listings import lifecycle
from apps.listings.models import Listing, PublicationState, StateReason

# A report's reason -> why a home is removed when our check confirms it.
REMOVE_FOR = {
    ReportReason.MONEY: StateReason.FRAUD,
    ReportReason.BROKER: StateReason.NOT_OWNER_CLAIM,
    ReportReason.UNFAIR: StateReason.POLICY_VIOLATION,
}
OPEN_LEAD = (LeadStatus.NEW, LeadStatus.CALLED, LeadStatus.NO_ANSWER)
LEAD_KEPT_OPEN = timedelta(days=30)  # the same number again within this = the same request


def file_report(listing: Listing, *, reason: str, note: str = "", reporter=None) -> Report:
    """Save a report. "They asked for money first" pauses a shown home at once (P0)."""
    with transaction.atomic():
        report = Report.objects.create(
            listing=listing,
            reason=reason,
            note=note.strip()[:1000],
            reporter=reporter,
            due_at=timezone.now() + DUE_WITHIN.get(reason, DUE_DEFAULT),
        )
        if reason == ReportReason.MONEY and listing.publication_state == PublicationState.PUBLISHED:
            lifecycle.pause(
                listing,
                by=None,
                reason=StateReason.REPORT_MONEY_ASKED,
                note=f"Report {report.public_id}",
            )
            report.paused_home = True
            report.save(update_fields=["paused_home"])
        audit.record(
            actor=reporter,
            action="report.filed",
            target=listing,
            changes={"report": [None, report.public_id], "reason": [None, reason]},
        )
    return report


def close_report(report: Report, *, by, outcome: str, note: str = "") -> Report:
    """Our team's check is done: remove the home, or show it again when the report paused it."""
    if report.outcome:
        return report
    listing = report.listing
    with transaction.atomic():
        listing.refresh_from_db()
        if outcome == ReportOutcome.REMOVED:
            if listing.publication_state not in (
                PublicationState.REMOVED,
                PublicationState.REJECTED,
            ):
                lifecycle.remove(
                    listing,
                    by=by,
                    reason=REMOVE_FOR.get(report.reason, StateReason.OTHER),
                    note=f"Report {report.public_id}",
                )
        elif (
            report.paused_home
            and listing.publication_state == PublicationState.PAUSED
            and listing.state_reason == StateReason.REPORT_MONEY_ASKED
        ):
            lifecycle.resume(listing, by=by, note=f"Report {report.public_id}: checked")
        report.outcome = outcome
        report.handled_by = by
        report.handled_at = timezone.now()
        report.handling_note = note
        report.save(update_fields=["outcome", "handled_by", "handled_at", "handling_note"])
        audit.record(
            actor=by,
            action="report.closed",
            target=listing,
            changes={"report": [None, report.public_id], "outcome": [None, outcome]},
        )
    return report


def request_call(
    *, phone: str, name: str, locality, listing_type: str, bhk: str, language: str
) -> tuple[OwnerLead, bool]:
    """An owner's "call me": a new request, or the one already open for this number."""
    phone_hash = OwnerLead.hash_for(phone)
    since = timezone.now() - LEAD_KEPT_OPEN
    open_lead = OwnerLead.objects.filter(
        phone_hash=phone_hash, status__in=OPEN_LEAD, created_at__gte=since
    ).first()
    if open_lead is not None:
        return open_lead, False
    lead = OwnerLead.objects.create(
        phone=phone,
        name=name.strip()[:80],
        locality=locality,
        listing_type=listing_type,
        bhk=bhk,
        language=language,
        said_yes_at=timezone.now(),
        notice_version=settings.PRIVACY_NOTICE_VERSION,
    )
    audit.record(actor=None, action="owner_lead.created", target=lead)
    return lead, True


def client_address(request: HttpRequest) -> str:
    """The caller's address as the rate limits see it (DJANGO_NUM_PROXIES proxies in front)."""
    proxies = settings.REST_FRAMEWORK.get("NUM_PROXIES") or 0
    forwarded = request.headers.get("X-Forwarded-For", "")
    if proxies and forwarded:
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        if hops:
            return hops[-min(proxies, len(hops))]
    return request.META.get("REMOTE_ADDR", "")


def too_many(request: HttpRequest, kind: str, *, limit: int, window_seconds: int = 3600) -> bool:
    """A small per-address limit for the website's open forms (reports, call requests)."""
    digest = hashlib.sha256(f"{kind}:{client_address(request)}".encode()).hexdigest()[:32]
    key = f"inbox:{kind}:{digest}"
    if cache.add(key, 1, window_seconds):
        return False
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, window_seconds)
        return False
    return count > limit
