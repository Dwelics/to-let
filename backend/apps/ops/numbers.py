"""The pilot's numbers (P4-I10 trimmed, plan M12 and G6), every one counted from the database
itself, so they always agree with it (apps/ops/tests/test_numbers.py checks them against
direct counts). No third-party tracker. Demo homes are counted only while demo mode is on
(a demo server or a laptop, never production), so a demo's page is not empty; the page says so.

Not counted yet: searches and home views (they need an events table; plan §18.4).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.db.models import Count
from django.db.models.functions import TruncWeek
from django.utils import timezone

from apps.inbox.models import LeadStatus, OwnerLead, Report
from apps.listings.models import ListerRole, Listing, Source
from apps.outbox.models import MessageStatus, OutboxMessage
from apps.seeker.models import CallAnswer, CallOutcome, ContactReveal, SavedSearch

WEEKS = 8


@dataclass
class Numbers:
    shown: int = 0  # VAL: verified available listings now
    shown_by_role: dict[str, int] = field(default_factory=dict)
    broker_share: float = 0.0
    freshness: dict[str, int] = field(default_factory=dict)
    supply: list[tuple[str, dict[str, int]]] = field(default_factory=list)
    numbers_seen: list[tuple[str, int, int]] = field(default_factory=list)
    answers: dict[str, int] = field(default_factory=dict)
    ghost_rate: float | None = None
    broker_ghost_rate: float | None = None
    moves: int = 0
    alerts_sent: int = 0
    saved_searches: int = 0
    reports_open: int = 0
    reports_late: int = 0
    owners_to_call: int = 0
    demo: bool = False  # demo mode: the sample homes are counted too


def ghost_rate(answers) -> float | None:
    """The share of calls where the home was gone or nobody answered."""
    counts = Counter(answers)
    total = sum(counts.values())
    if not total:
        return None
    return round((counts[CallAnswer.RENTED] + counts[CallAnswer.NO_ANSWER]) / total, 3)


def _counted(queryset, field: str = "source"):
    """Real homes only, unless demo mode is on (then the sample homes count too)."""
    if settings.DEMO_MODE:
        return queryset
    return queryset.exclude(**{field: Source.DEMO})


def pilot_numbers(now=None) -> Numbers:
    now = now or timezone.now()
    n = Numbers(demo=settings.DEMO_MODE)
    shown = _counted(Listing.objects.for_seekers(now))
    n.shown = shown.count()
    n.shown_by_role = dict(
        shown.order_by()
        .values_list("lister_role")
        .annotate(c=Count("pk"))
        .values_list("lister_role", "c")
    )
    if n.shown:
        n.broker_share = round(n.shown_by_role.get(ListerRole.BROKER, 0) / n.shown, 3)
    ages = [(now - when).days for when in shown.values_list("last_confirmed_at", flat=True)]
    n.freshness = {
        "0-2 days": sum(1 for a in ages if a <= 2),
        "3-5 days": sum(1 for a in ages if 3 <= a <= 5),
        "6-7 days": sum(1 for a in ages if a >= 6),
    }
    since = now - timedelta(weeks=WEEKS)
    weekly = (
        _counted(Listing.objects.all())
        .filter(published_at__gte=since)
        .annotate(week=TruncWeek("published_at"))
        .order_by()
        .values_list("week", "source")
        .annotate(c=Count("pk"))
    )
    by_week: dict[str, dict[str, int]] = {}
    for week, source, count in weekly:
        by_week.setdefault(week.date().isoformat(), {})[source] = count
    n.supply = sorted(by_week.items(), reverse=True)
    reveals = (
        _counted(ContactReveal.objects.all(), "listing__source")
        .filter(created_at__gte=since)
        .annotate(week=TruncWeek("created_at"))
        .values("week")
        .annotate(seen=Count("pk"), people=Count("user", distinct=True))
        .order_by("-week")
    )
    n.numbers_seen = [(r["week"].date().isoformat(), r["seen"], r["people"]) for r in reveals]
    outcomes = _counted(CallOutcome.objects.all(), "listing__source")
    answers = list(outcomes.values_list("answer", flat=True))
    n.answers = dict(Counter(answers))
    n.ghost_rate = ghost_rate(answers)
    n.broker_ghost_rate = ghost_rate(
        outcomes.filter(listing__lister_role=ListerRole.BROKER).values_list("answer", flat=True)
    )
    n.moves = n.answers.get(CallAnswer.MOVING_IN, 0)
    n.alerts_sent = OutboxMessage.objects.filter(
        template="seeker_alert", status=MessageStatus.SENT
    ).count()
    n.saved_searches = SavedSearch.objects.filter(stopped_at__isnull=True).count()
    n.reports_open = Report.objects.filter(outcome="").count()
    n.reports_late = Report.objects.filter(outcome="", due_at__lt=now).count()
    n.owners_to_call = OwnerLead.objects.filter(status=LeadStatus.NEW).count()
    return n
