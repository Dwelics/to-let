"""Report a problem (P4-I08) and "List your home free" (P4-I15)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from apps.core.models import AuditLog
from apps.inbox import service
from apps.inbox.models import LeadStatus, OwnerLead, Report, ReportOutcome, ReportReason
from apps.listings.models import Listing, PublicationState, StateReason
from apps.listings.tests.factories import make_listing_in, make_locality
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN, REVIEWER, sync_roles
from apps.ops.tests.factories import make_staff

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh_limits():
    cache.clear()
    yield
    cache.clear()


def text(response) -> str:
    return response.content.decode()


def shown() -> Listing:
    return make_listing_in(PublicationState.PUBLISHED)


# --- Report a problem -------------------------------------------------------------------------


def test_a_homes_page_links_the_report_form_and_it_opens_in_both_languages():
    listing = shown()

    home = text(Client().get(f"/homes/{listing.public_id}/"))
    form = Client().get(f"/homes/{listing.public_id}/report/")
    kannada = text(Client().get(f"/homes/{listing.public_id}/report/?lang=kn"))

    assert f'href="/homes/{listing.public_id}/report/"' in home
    assert form.status_code == 200
    assert "They asked for money before I saw the home" in text(form)
    assert "ಏನು ಸಮಸ್ಯೆ?" in kannada


def test_money_asked_pauses_the_home_at_once_and_is_due_first():
    listing = shown()

    response = Client().post(f"/homes/{listing.public_id}/report/", {"reason": "money"})

    report = Report.objects.get(listing=listing)
    listing.refresh_from_db()
    assert response.status_code == 200
    assert report.public_id in text(response)
    assert "1930" in text(response)
    assert listing.publication_state == PublicationState.PAUSED
    assert listing.state_reason == StateReason.REPORT_MONEY_ASKED
    assert report.paused_home
    assert report.due_at <= timezone.now() + timedelta(hours=4)
    assert AuditLog.objects.filter(action="report.filed").exists()
    assert not Listing.objects.for_seekers().filter(pk=listing.pk).exists()


def test_other_reports_wait_for_the_team_without_hiding_the_home():
    listing = shown()

    Client().post(f"/homes/{listing.public_id}/report/", {"reason": "wrong", "note": "Rent is 30k"})

    report = Report.objects.get(listing=listing)
    listing.refresh_from_db()
    assert listing.publication_state == PublicationState.PUBLISHED
    assert report.note == "Rent is 30k"
    assert not report.paused_home


def test_a_report_needs_a_reason():
    listing = shown()

    response = Client().post(f"/homes/{listing.public_id}/report/", {"reason": "bored"})

    assert response.status_code == 400
    assert "Choose what happened" in text(response)
    assert not Report.objects.exists()


def test_a_home_not_shown_cannot_be_reported_and_reports_are_limited_per_address():
    hidden = make_listing_in(PublicationState.SUBMITTED)
    assert Client().get(f"/homes/{hidden.public_id}/report/").status_code == 404

    listing = shown()
    client = Client()
    for _ in range(10):
        client.post(f"/homes/{listing.public_id}/report/", {"reason": "other"})
    eleventh = client.post(f"/homes/{listing.public_id}/report/", {"reason": "other"})

    assert eleventh.status_code == 400
    assert Report.objects.count() == 10


def test_reporting_needs_the_forms_safety_token():
    listing = shown()

    response = Client(enforce_csrf_checks=True).post(
        f"/homes/{listing.public_id}/report/", {"reason": "money"}
    )

    assert response.status_code == 403
    assert not Report.objects.exists()


def test_checked_no_problem_shows_a_paused_home_again():
    listing = shown()
    report = service.file_report(listing, reason=ReportReason.MONEY)
    sync_roles()
    admin = make_staff(OPS_ADMIN)

    service.close_report(report, by=admin, outcome=ReportOutcome.NO_PROBLEM, note="Owner ok")

    listing.refresh_from_db()
    report.refresh_from_db()
    assert listing.publication_state == PublicationState.PUBLISHED
    assert report.outcome == ReportOutcome.NO_PROBLEM
    assert report.handled_by == admin
    assert AuditLog.objects.filter(action="report.closed").exists()


def test_checked_removed_takes_the_home_down_for_good():
    listing = shown()
    report = service.file_report(listing, reason=ReportReason.BROKER)
    sync_roles()

    service.close_report(report, by=make_staff(OPS_ADMIN), outcome=ReportOutcome.REMOVED)

    listing.refresh_from_db()
    assert listing.publication_state == PublicationState.REMOVED
    assert listing.state_reason == StateReason.NOT_OWNER_CLAIM


def test_the_queue_is_for_ops_admins_and_marks_late_reports():
    listing = shown()
    report = service.file_report(listing, reason=ReportReason.OTHER)
    Report.objects.filter(pk=report.pk).update(due_at=timezone.now() - timedelta(hours=1))
    sync_roles()
    ops = Client()
    ops.force_login(make_staff(OPS_ADMIN))
    reviewer = Client()
    reviewer.force_login(make_staff(REVIEWER))

    queue = ops.get("/admin/inbox/report/?open=yes")

    assert queue.status_code == 200
    assert "(late)" in text(queue)
    assert reviewer.get("/admin/inbox/report/").status_code == 403


# --- List your home free ------------------------------------------------------------------


def test_the_owners_page_offers_posting_it_yourself_first():
    page = text(Client().get("/list-your-home/"))

    assert "data-post-yourself" in page
    assert 'href="/post/phone/?as=owner"' in page
    assert page.index("data-post-yourself") < page.index('id="call-me"')


def test_an_owner_leaves_a_number_and_says_yes_to_our_call():
    area = make_locality()

    response = Client().post(
        "/list-your-home/",
        {
            "area": area.slug,
            "type": "rent",
            "bhk": "2bhk",
            "name": "Lakshmi",
            "phone": "98765 43210",
            "yes": "1",
        },
    )

    lead = OwnerLead.objects.get()
    assert response.status_code == 200
    assert "We&#x27;ll call you" in text(response) or "call you" in text(response)
    assert "9876543210" not in text(response)  # masked on the thank-you page
    assert lead.phone == "+919876543210"
    assert lead.status == LeadStatus.NEW
    assert lead.said_yes_at is not None
    assert lead.notice_version


@pytest.mark.parametrize(
    ("form", "says"),
    [
        ({"phone": "12345", "yes": "1"}, "10-digit mobile number"),
        ({"phone": "9876543210"}, "Tick yes"),
    ],
)
def test_a_wrong_number_or_no_yes_is_refused(form, says):
    response = Client().post("/list-your-home/", form)

    assert response.status_code == 400
    assert says in text(response)
    assert not OwnerLead.objects.exists()


def test_the_same_number_again_is_the_same_request():
    client = Client()
    client.post("/list-your-home/", {"phone": "9876543210", "yes": "1"})

    again = client.post("/list-your-home/", {"phone": "+91 98765 43210", "yes": "1"})

    assert OwnerLead.objects.count() == 1
    assert "We already have your number" in text(again)


def test_owners_numbers_show_only_to_the_team_that_calls_back():
    Client().post("/list-your-home/", {"phone": "9876543210", "yes": "1"})
    sync_roles()
    field = Client()
    field.force_login(make_staff(FIELD_TEAM))
    reviewer_only = make_staff()
    reviewer_only.groups.set(Group.objects.filter(name=REVIEWER))
    other = Client()
    other.force_login(reviewer_only)

    page = text(field.get("/admin/inbox/ownerlead/"))

    assert "+919876543210" in page
    assert other.get("/admin/inbox/ownerlead/").status_code == 403


# --- Homes to confirm (P4-I06, the phone round) ---------------------------------------------------


def test_the_phone_round_lists_old_answers_and_records_still_free():
    old = make_listing_in(PublicationState.PUBLISHED)
    Listing.objects.filter(pk=old.pk).update(last_confirmed_at=timezone.now() - timedelta(days=6))
    fresh = make_listing_in(PublicationState.PUBLISHED)
    sync_roles()
    team = Client()
    team.force_login(make_staff(FIELD_TEAM))

    page = text(team.get("/admin/inbox/hometoconfirm/"))
    assert old.public_id in page
    assert fresh.public_id not in page
    assert 'href="tel:' in page  # the field team may call the owner

    team.post("/admin/inbox/hometoconfirm/", {"action": "still_free", "_selected_action": [old.pk]})

    old.refresh_from_db()
    assert old.last_confirmed_at > timezone.now() - timedelta(minutes=5)
    assert old.last_confirmed_source == "owner_call"
