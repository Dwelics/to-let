"""The pilot's numbers (P4-I10) agree with direct counts, and only ops admins see them."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.inbox import service
from apps.inbox.models import ReportReason
from apps.listings.models import Listing, PublicationState, Source
from apps.listings.tests.factories import make_listing_in
from apps.ops.numbers import ghost_rate, pilot_numbers
from apps.ops.roles import OPS_ADMIN, REVIEWER, sync_roles
from apps.ops.tests.factories import make_staff
from apps.seeker.models import CallOutcome, ContactReveal

pytestmark = pytest.mark.django_db


def test_the_numbers_agree_with_direct_counts():
    owner_home = make_listing_in(PublicationState.PUBLISHED)
    broker_home = make_listing_in(
        PublicationState.PUBLISHED, lister_role="broker", brokerage_amount=10000
    )
    make_listing_in(PublicationState.PUBLISHED, source=Source.DEMO)  # never counted
    make_listing_in(PublicationState.SUBMITTED)  # not shown
    Listing.objects.filter(pk=broker_home.pk).update(
        last_confirmed_at=timezone.now() - timedelta(days=4)
    )
    people = [
        User.objects.create_user(username=f"p{n}", phone=f"98765001{n:02d}") for n in range(3)
    ]
    for person, home, answer in (
        (people[0], owner_home, "free"),
        (people[1], owner_home, "no_answer"),
        (people[2], broker_home, "rented"),
    ):
        ContactReveal.objects.create(
            user=person, listing=home, channel="call", day=timezone.localdate()
        )
        CallOutcome.objects.create(user=person, listing=home, answer=answer)
    service.file_report(owner_home, reason=ReportReason.WRONG)

    n = pilot_numbers()

    shown = Listing.objects.for_seekers().exclude(source=Source.DEMO)
    assert n.shown == shown.count() == 2
    assert n.shown_by_role == {"owner": 1, "broker": 1}
    assert n.broker_share == 0.5
    assert n.freshness == {"0-2 days": 1, "3-5 days": 1, "6-7 days": 0}
    assert sum(seen for _week, seen, _people in n.numbers_seen) == ContactReveal.objects.count()
    assert n.answers == {"free": 1, "no_answer": 1, "rented": 1}
    assert n.ghost_rate == round(2 / 3, 3)
    assert n.broker_ghost_rate == 1.0
    assert n.reports_open == 1


def test_no_answers_means_no_ghost_rate():
    assert ghost_rate([]) is None


def test_demo_homes_count_only_in_demo_mode_and_the_page_says_so(settings):
    sync_roles()
    make_listing_in(PublicationState.PUBLISHED)
    demo_home = make_listing_in(PublicationState.PUBLISHED, source=Source.DEMO)
    person = User.objects.create_user(username="d1", phone="9876500199")
    CallOutcome.objects.create(user=person, listing=demo_home, answer="moving_in")
    ops = Client()
    ops.force_login(make_staff(OPS_ADMIN))

    real = pilot_numbers()
    assert (real.shown, real.moves, real.demo) == (1, 0, False)
    assert "data-demo-note" not in ops.get("/admin/ops/pilotnumbers/").content.decode()

    settings.DEMO_MODE = True
    demo = pilot_numbers()
    assert (demo.shown, demo.moves, demo.demo) == (2, 1, True)
    assert "data-demo-note" in ops.get("/admin/ops/pilotnumbers/").content.decode()


def test_only_ops_admins_open_the_numbers_page():
    sync_roles()
    ops = Client()
    ops.force_login(make_staff(OPS_ADMIN))
    reviewer = Client()
    reviewer.force_login(make_staff(REVIEWER))

    page = ops.get("/admin/ops/pilotnumbers/")

    assert page.status_code == 200
    assert "Pilot numbers" in page.content.decode()
    assert reviewer.get("/admin/ops/pilotnumbers/").status_code == 403
