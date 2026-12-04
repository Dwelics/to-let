"""The review API behind the simple review screen (task P3-I11, the F5 designs). The screens
themselves are tested in a real browser by scripts/e2e_review.py."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.contrib.gis.geos import Point
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.core.models import AuditLog
from apps.listings.models import (
    AvailabilityEvent,
    AvailabilityState,
    ConfirmationSource,
    PublicationState,
    VerificationLevel,
)
from apps.listings.tests.factories import HSR_POINT, make_home, make_listing_in
from apps.media.models import MediaKind, MediaStatus
from apps.media.tests.factories import make_media
from apps.ops.models import VerificationRecord
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.ops.tests.factories import make_staff
from apps.review.tests.helpers import client_for, home_url, sent_home

pytestmark = pytest.mark.django_db

PASSWORD = "x" * 12  # apps/ops/tests/factories.make_staff
# Every call of the screen, as (method, url builder). {id} = a listing's public id.
CALLS = [
    ("get", "/api/v1/review/me"),
    ("get", "/api/v1/review/queue"),
    ("get", "/api/v1/review/homes/{id}"),
    ("post", "/api/v1/review/homes/{id}/open"),
    ("post", "/api/v1/review/homes/{id}/approve"),
    ("post", "/api/v1/review/homes/{id}/send-back"),
    ("post", "/api/v1/review/homes/{id}/reject"),
    ("post", "/api/v1/review/homes/{id}/still-free"),
    ("post", "/api/v1/review/homes/{id}/rented"),
    ("post", "/api/v1/review/homes/{id}/remove"),
    ("post", "/api/v1/review/homes/{id}/check"),
    ("post", "/api/v1/review/homes/{id}/owner-phone"),
    ("post", "/api/v1/review/homes/{id}/media/x/voice"),
]


def call(client, method: str, url: str, listing, body=None):
    url = url.format(id=listing.public_id)
    if method == "get":
        return client.get(url)
    return client.post(url, body or {}, format="json")


def staff_with(*permissions: str) -> User:
    """A staff member holding exactly these permissions (no role group)."""
    user = make_staff()
    for name in permissions:
        app_label, codename = name.split(".")
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label=app_label, codename=codename)
        )
    return User.objects.get(pk=user.pk)  # a fresh object: no cached permissions


REVIEW_ONLY = ("listings.view_listing", "listings.review_listing")


def audit_rows(action: str):
    return AuditLog.objects.filter(action=action)


# --- Who may use it -------------------------------------------------------------------------------


class TestAccess:
    @pytest.mark.parametrize(("method", "url"), CALLS)
    def test_nobody_signed_in_gets_in(self, sent, method, url):
        response = call(APIClient(), method, url, sent)

        assert response.status_code == 403
        assert response.json()["error"] == "not_authenticated"

    @pytest.mark.parametrize(("method", "url"), CALLS)
    def test_the_field_team_role_is_not_enough(self, sent, team, method, url):
        response = call(client_for(team), method, url, sent)

        assert response.status_code == 403
        assert response.json()["error"] == "no_role"
        assert sent.__class__.objects.get(pk=sent.pk).publication_state == "submitted"

    def test_a_seeker_account_is_not_a_team_account(self, sent, django_user_model):
        seeker = django_user_model.objects.create_user(username="seeker-1")

        response = client_for(seeker).get("/api/v1/review/queue")

        assert response.status_code == 403
        assert response.json()["error"] == "no_role"

    def test_reviewers_and_ops_admins_get_in(self, sent, reviewer, admin):
        for user in (reviewer, admin):
            assert client_for(user).get("/api/v1/review/queue").status_code == 200

    def test_another_website_cannot_press_a_button(self, sent, reviewer):
        browser = APIClient(enforce_csrf_checks=True)
        browser.force_login(reviewer)

        response = browser.post(home_url(sent, "approve"), {}, format="json")

        assert response.status_code == 403
        assert response.json()["error"] == "permission_denied"
        sent.refresh_from_db()
        assert sent.publication_state == PublicationState.SUBMITTED

    def test_answers_are_never_kept_by_the_browser(self, api, sent):
        assert api.get(home_url(sent))["Cache-Control"] == "no-store"
        assert api.post(home_url(sent, "owner-phone"))["Cache-Control"] == "no-store"


class TestSignIn:
    def _sign_in(self, client: APIClient, username: str, password: str = PASSWORD, page="review"):
        client.get(f"/{page}/")
        token = client.cookies["csrftoken"].value
        return client.post(
            f"/api/v1/{page if page == 'review' else 'team'}/signin",
            {"username": username, "password": password},
            format="json",
            HTTP_X_CSRFTOKEN=token,
        )

    def test_a_reviewer_signs_in_with_the_staff_password(self, reviewer):
        browser = APIClient(enforce_csrf_checks=True)

        response = self._sign_in(browser, reviewer.username)

        assert response.status_code == 200
        assert response.json() == {"user": reviewer.username, "name": "Asha", "language": "en"}
        assert browser.get("/api/v1/review/queue").status_code == 200

    def test_the_field_team_role_gets_no_session_here(self, team):
        browser = APIClient(enforce_csrf_checks=True)

        response = self._sign_in(browser, team.username)

        assert response.status_code == 403
        assert response.json()["error"] == "no_role"
        assert browser.get("/api/v1/review/queue").json()["error"] == "not_authenticated"

    def test_a_wrong_password_signs_nobody_in(self, reviewer):
        response = self._sign_in(APIClient(enforce_csrf_checks=True), reviewer.username, "wrong")

        assert response.status_code == 400
        assert response.json()["error"] == "wrong_password"

    def test_the_wrong_password_count_is_shared_with_the_team_page(self, reviewer):
        browser = APIClient(enforce_csrf_checks=True)
        for _ in range(10):
            self._sign_in(browser, reviewer.username, "wrong", page="team")

        response = self._sign_in(browser, reviewer.username)  # even the right password waits

        assert response.status_code == 429
        assert response.json()["error"] == "signin_locked"

    def test_me_sets_the_csrf_cookie(self, api):
        response = api.get("/api/v1/review/me")

        assert response.status_code == 200
        assert "csrftoken" in response.cookies


# --- The queue (F5-01) -------------------------------------------------------------------------


class TestQueue:
    def test_homes_waiting_the_longest_waiting_first(self, api, area, team):
        first, second = sent_home(area, team), sent_home(area, team)
        make_listing_in(PublicationState.DRAFT, home=make_home(locality=area))
        make_listing_in(PublicationState.PUBLISHED, home=make_home(locality=area))
        make_listing_in(PublicationState.NEEDS_CORRECTION, home=make_home(locality=area))

        body = api.get("/api/v1/review/queue").json()

        assert body["count"] == 2
        assert [row["id"] for row in body["homes"]] == [first.public_id, second.public_id]
        assert body["homes"][0] == {
            "id": first.public_id,
            "bhk": "2bhk",
            "area": "HSR Sector 2",
            "posted": "",  # our team's home, not one posted on the website (ADR-0011)
            "added_by": "Priya",
            "waiting_minutes": 0,
            "state": "submitted",
        }
        assert body["oldest_minutes"] == 0

    def test_opening_a_home_doesnt_move_it_in_the_list(self, api, area, team):
        first, second = sent_home(area, team), sent_home(area, team)

        api.post(home_url(first, "open"))  # its state changes now: the list must not care

        rows = api.get("/api/v1/review/queue").json()["homes"]
        assert [row["id"] for row in rows] == [first.public_id, second.public_id]
        assert rows[0]["state"] == "in_review"

    def test_an_empty_queue(self, api):
        assert api.get("/api/v1/review/queue").json() == {
            "count": 0,
            "oldest_minutes": None,
            "homes": [],
        }


# --- One home (F5-02, F5-03) -------------------------------------------------------------------


class TestOneHome:
    def test_opening_a_home_starts_its_review(self, api, sent, reviewer):
        response = api.post(home_url(sent, "open"))

        assert response.status_code == 200
        assert response.json()["state"] == "in_review"
        assert audit_rows("listing.start_review").get().actor == reviewer
        api.post(home_url(sent, "open"))  # again: nothing new
        assert audit_rows("listing.start_review").count() == 1

    def test_a_home_no_longer_waiting_cannot_be_opened(self, api, area):
        live = make_listing_in(PublicationState.PUBLISHED, home=make_home(locality=area))

        response = api.post(home_url(live, "open"))

        assert response.status_code == 409
        assert response.json()["error"] == "wrong_state"

    def test_an_unknown_home(self, api):
        response = api.get("/api/v1/review/homes/nothing")

        assert response.status_code == 404
        assert response.json()["error"] == "not_found"

    def test_the_facts_in_codes_and_values(self, api, area, team):
        listing = sent_home(
            area,
            team,
            rent_amount=22000,
            deposit_amount=132000,
            maintenance_amount=1500,
            painting_charge_amount=None,
            notice_period_months=2,
            tenant_types=["family", "bachelor_women"],
            field_note="Water comes every 2 days.",
        )
        other = sent_home(area, team, point=Point(77.6450, 12.9150, srid=4326))

        body = api.post(home_url(listing, "open")).json()

        assert body["position"] == {"n": 1, "total": 2}
        assert api.get(home_url(other)).json()["position"] == {"n": 2, "total": 2}
        assert body["area"] == "HSR Sector 2"
        assert body["home"]["bhk"] == "2bhk"
        assert body["listing"]["rent_amount"] == 22000
        assert body["listing"]["deposit_amount"] == 132000
        assert body["listing"]["painting_charge_amount"] is None  # "Ask owner", never 0
        assert body["listing"]["tenant_types"] == ["family", "bachelor_women"]
        assert body["availability"] == {"state": "available_now", "date": None}
        assert body["confirmed"] == {"source": "owner_call", "days": 0}
        assert body["added_by"] == "Priya"
        assert body["pin"] == {"inside": True, "area": "HSR Sector 2"}
        assert body["note"] == "Water comes every 2 days."

    def test_only_what_seekers_will_see_comes_as_links(self, api, sent):
        voice = make_media(sent, kind=MediaKind.VOICE_NOTE, duration_seconds=23.6)
        board = sent.media.get(kind=MediaKind.BOARD_PHOTO)
        hidden = make_media(sent, kind=MediaKind.PHOTO, uploaded_by=None)
        sent.media.filter(pk=hidden.pk).update(status="processing")  # not ready: not shown

        body = api.get(home_url(sent)).json()

        assert len(body["photos"]) == 3  # the 3 ready photos the owner allows
        assert {photo["kind"] for photo in body["photos"]} == {"photo"}
        assert all("/public/media/" in photo["display"] for photo in body["photos"])
        assert body["board"] == {"id": board.public_id}
        assert body["voice_notes"] == [{"id": voice.public_id, "seconds": 24}]
        text = json.dumps(body)
        assert "private/" not in text  # no link to the board, a voice note or an original
        assert sent.lister.phone[-10:] not in text  # the owner's number is never in it
        assert "12.9116" not in text
        assert "77.6387" not in text

    def test_team_photos_without_the_owners_permission_are_not_shown(self, api, sent):
        from apps.privacy.models import ConsentRecord

        for record in ConsentRecord.objects.active().filter(listing=sent):
            record.withdraw(timezone.now())

        body = api.get(home_url(sent)).json()

        assert body["photos"] == []
        assert {"code": "incomplete", "missing": [{"code": "photos", "count": 3}]} in body[
            "warnings"
        ]


class TestWarnings:
    def codes(self, api, listing) -> list[dict]:
        return api.get(home_url(listing)).json()["warnings"]

    def test_a_clean_home_has_none(self, api, sent):
        assert self.codes(api, sent) == []

    def test_an_old_answer_comes_first(self, api, area, team):
        old = timezone.now() - timedelta(days=9)
        listing = sent_home(area, team, last_confirmed_at=old)

        assert self.codes(api, listing)[0] == {"code": "old_answer", "days": 9}

    def test_the_same_photo_on_another_home(self, api, area, team, sent):
        photo = sent.media.filter(kind=MediaKind.PHOTO).first()
        elsewhere = make_listing_in(PublicationState.PUBLISHED, home=make_home(locality=area))
        make_media(elsewhere, sha256=photo.sha256, phash=photo.phash)

        assert {"code": "same_photo"} in self.codes(api, sent)

    def test_a_photo_taken_far_from_the_pin(self, api, sent):
        photo = sent.media.filter(kind=MediaKind.PHOTO).first()
        photo.capture_gps = "12.9216,77.6387"  # about 1.1 km north of the pin
        photo.save()

        found = [w for w in self.codes(api, sent) if w["code"] == "far_photo"]

        assert len(found) == 1
        assert 1100 <= found[0]["metres"] <= 1125

    def test_a_photo_near_the_pin_is_fine(self, api, sent):
        photo = sent.media.filter(kind=MediaKind.PHOTO).first()
        photo.capture_gps = "12.9117,77.6388"  # about 15 m away
        photo.save()

        assert self.codes(api, sent) == []

    def test_another_home_at_almost_the_same_place(self, api, area, team, sent):
        make_home(locality=area, location=Point(77.63875, 12.9116, srid=4326), bhk="2bhk")

        assert {"code": "same_place", "bhk": "2bhk"} in self.codes(api, sent)

    def test_a_pin_outside_the_homes_area(self, api, area, team):
        listing = sent_home(area, team, point=Point(77.70, 12.95, srid=4326))

        assert {"code": "pin_outside", "area": "HSR Sector 2"} in self.codes(api, listing)
        assert api.get(home_url(listing)).json()["pin"] == {
            "inside": False,
            "area": "HSR Sector 2",
        }

    def test_a_blurry_photo_names_its_room(self, api, sent):
        photo = sent.media.filter(kind=MediaKind.PHOTO).first()
        photo.blur_score, photo.room = 12.0, "kitchen"
        photo.save()

        assert {"code": "quality", "flag": "blurry", "room": "kitchen"} in self.codes(api, sent)


class TestButtons:
    def test_a_reviewer_may_decide_but_remove_only_for_the_owner(self, api, sent):
        can = api.get(home_url(sent)).json()["can"]

        assert can == {
            "approve": True,
            "send_back": ["missing_details", "media_problem", "price_or_terms", "wording", "other"],
            "reject": [
                "not_available",
                "out_of_area",
                "bait_or_fake",
                "discriminatory",
                "duplicate",
                "lister_unreachable",
                "other",
            ],
            "still_free": True,
            "rented": True,
            "remove": ["owner_withdrew"],
            "check": True,
            "call": True,
        }

    def test_an_ops_admin_may_remove_for_any_reason(self, sent, admin):
        can = client_for(admin).get(home_url(sent)).json()["can"]

        assert can["remove"] == [
            "owner_withdrew",
            "not_owner_claim",
            "fraud",
            "duplicate",
            "policy_violation",
            "other",
        ]

    def test_a_shown_home_has_no_review_buttons(self, api, area):
        live = make_listing_in(PublicationState.PUBLISHED, home=make_home(locality=area))

        can = api.get(home_url(live)).json()["can"]

        assert (can["approve"], can["send_back"], can["reject"]) == (False, [], [])


# --- Decisions -------------------------------------------------------------------------------


class TestShowToSeekers:
    def test_show_publishes_through_the_lifecycle(self, api, sent, reviewer):
        api.post(home_url(sent, "open"))

        response = api.post(home_url(sent, "approve"))

        assert response.status_code == 200
        assert response.json() == {
            "id": sent.public_id,
            "state": "published",
            "left": 0,
            "next": None,
        }
        sent.refresh_from_db()
        assert sent.publication_state == PublicationState.PUBLISHED
        assert audit_rows("listing.approve").get().actor == reviewer

    def test_a_home_nobody_opened_is_started_first(self, api, sent):
        response = api.post(home_url(sent, "approve"))

        assert response.json()["state"] == "published"
        assert audit_rows("listing.start_review").count() == 1

    def test_the_next_home_is_the_longest_waiting(self, api, area, team, sent):
        later = sent_home(area, team, point=Point(77.6450, 12.9150, srid=4326))

        body = api.post(home_url(sent, "approve")).json()

        assert (body["left"], body["next"]) == (1, later.public_id)

    def test_an_old_answer_must_be_asked_again_first(self, api, area, team):
        old = timezone.now() - timedelta(days=9)
        listing = sent_home(area, team, last_confirmed_at=old)

        response = api.post(home_url(listing, "approve"))

        assert response.status_code == 409
        assert response.json()["error"] == "confirmation_too_old"
        listing.refresh_from_db()
        assert listing.publication_state == PublicationState.IN_REVIEW

    def test_still_free_after_the_call_then_show(self, api, area, team, reviewer):
        listing = sent_home(area, team, last_confirmed_at=timezone.now() - timedelta(days=9))

        response = api.post(home_url(listing, "still-free"))

        assert response.status_code == 200
        assert response.json()["confirmed"] == {"source": "ops_call", "days": 0}
        assert response.json()["warnings"] == []
        event = AvailabilityEvent.objects.filter(listing=listing).latest("pk")
        assert (event.source, event.actor) == (ConfirmationSource.OPS_CALL, reviewer)
        assert api.post(home_url(listing, "approve")).json()["state"] == "published"

    def test_still_free_keeps_a_coming_date(self, api, area, team):
        coming = timezone.localdate() + timedelta(days=10)
        listing = sent_home(
            area, team, availability_state=AvailabilityState.AVAILABLE_FROM, available_from=coming
        )

        body = api.post(home_url(listing, "still-free")).json()

        assert body["availability"] == {"state": "available_from", "date": coming.isoformat()}

    def test_still_free_after_the_date_means_free_now(self, api, area, team):
        passed = timezone.localdate() - timedelta(days=1)
        listing = sent_home(
            area, team, availability_state=AvailabilityState.AVAILABLE_FROM, available_from=passed
        )

        body = api.post(home_url(listing, "still-free")).json()

        assert body["availability"] == {"state": "available_now", "date": None}

    def test_a_missing_photo_is_named(self, api, sent):
        sent.media.filter(kind=MediaKind.PHOTO).first().delete()

        response = api.post(home_url(sent, "approve"))

        assert response.status_code == 409
        assert response.json()["error"] == "incomplete"
        assert response.json()["missing"] == [{"code": "photos", "count": 1}]

    def test_deciding_twice(self, api, sent):
        api.post(home_url(sent, "approve"))

        response = api.post(home_url(sent, "reject"), {"reason": "other"}, format="json")

        assert response.status_code == 409
        assert response.json()["error"] == "wrong_state"


class TestSendBackAndReject:
    def test_send_back_with_a_reason_and_a_note(self, api, sent, reviewer):
        response = api.post(
            home_url(sent, "send-back"),
            {"reason": "media_problem", "note": "Take the kitchen again."},
            format="json",
        )

        assert response.json()["state"] == "needs_correction"
        sent.refresh_from_db()
        assert (sent.publication_state, sent.state_reason) == ("needs_correction", "media_problem")
        row = audit_rows("listing.request_correction").get()
        assert (row.actor, row.reason, row.note) == (
            reviewer,
            "media_problem",
            "Take the kitchen again.",
        )

    def test_send_back_with_a_spoken_note(self, api, sent, reviewer):
        spoken = make_media(sent, kind=MediaKind.REVIEW_NOTE, uploaded_by=reviewer)

        response = api.post(
            home_url(sent, "send-back"),
            {"reason": "media_problem", "voice": spoken.public_id},
            format="json",
        )

        assert response.json()["state"] == "needs_correction"
        row = audit_rows("listing.request_correction").get()
        assert row.changes["voice_note"] == spoken.public_id

    @pytest.mark.parametrize("whose", ["another reviewer", "another home", "a team voice note"])
    def test_only_my_own_spoken_note_of_this_home_goes_with_it(
        self, api, sent, reviewer, area, team, whose
    ):
        if whose == "another reviewer":
            spoken = make_media(sent, kind=MediaKind.REVIEW_NOTE, uploaded_by=make_staff(REVIEWER))
        elif whose == "another home":
            other = sent_home(area, team, point=Point(77.6392, 12.9121, srid=4326))
            spoken = make_media(other, kind=MediaKind.REVIEW_NOTE, uploaded_by=reviewer)
        else:
            spoken = make_media(sent, kind=MediaKind.VOICE_NOTE, uploaded_by=reviewer)

        response = api.post(
            home_url(sent, "send-back"),
            {"reason": "media_problem", "voice": spoken.public_id},
            format="json",
        )

        assert (response.status_code, response.json()["error"]) == (400, "voice_note_missing")
        sent.refresh_from_db()
        assert sent.publication_state == PublicationState.SUBMITTED  # nothing changed

    def test_a_spoken_note_still_uploading_is_refused(self, api, sent, reviewer):
        waiting = MediaStatus.AWAITING_UPLOAD
        spoken = make_media(sent, kind=MediaKind.REVIEW_NOTE, uploaded_by=reviewer, status=waiting)

        response = api.post(
            home_url(sent, "send-back"),
            {"reason": "media_problem", "voice": spoken.public_id},
            format="json",
        )

        assert response.json()["error"] == "voice_note_missing"

    def test_send_back_needs_a_reason_from_its_list(self, api, sent):
        no_reason = api.post(home_url(sent, "send-back"), {}, format="json")
        wrong_list = api.post(home_url(sent, "send-back"), {"reason": "fraud"}, format="json")

        assert (no_reason.status_code, no_reason.json()["error"]) == (400, "invalid")
        assert no_reason.json()["fields"] == {"reason": "required"}
        assert (wrong_list.status_code, wrong_list.json()["error"]) == (400, "bad_reason")

    def test_reject_is_final(self, api, sent):
        response = api.post(home_url(sent, "reject"), {"reason": "bait_or_fake"}, format="json")

        assert response.json()["state"] == "rejected"
        sent.refresh_from_db()
        assert (sent.publication_state, sent.state_reason) == ("rejected", "bait_or_fake")
        again = api.post(home_url(sent, "open"))
        assert again.json()["error"] == "wrong_state"


class TestRareActions:
    def test_owner_says_rented(self, api, sent, reviewer):
        response = api.post(home_url(sent, "rented"))

        assert response.json()["state"] == "closed_rented"
        event = AvailabilityEvent.objects.filter(listing=sent, kind="rented").get()
        assert (event.source, event.actor) == (ConfirmationSource.OPS_CALL, reviewer)

    def test_a_reviewer_removes_only_when_the_owner_withdrew(self, api, sent):
        refused = api.post(home_url(sent, "remove"), {"reason": "fraud"}, format="json")
        assert (refused.status_code, refused.json()["error"]) == (403, "no_role")

        done = api.post(home_url(sent, "remove"), {"reason": "owner_withdrew"}, format="json")

        assert done.json()["state"] == "removed"

    def test_an_ops_admin_removes_for_fraud(self, sent, admin):
        response = client_for(admin).post(
            home_url(sent, "remove"), {"reason": "fraud"}, format="json"
        )

        assert response.json()["state"] == "removed"

    def test_record_a_check(self, api, sent, reviewer):
        response = api.post(
            home_url(sent, "check"),
            {"level": "l1_owner_callback", "result": "passed"},
            format="json",
        )

        assert response.status_code == 200
        sent.refresh_from_db()
        assert sent.verification_level == VerificationLevel.OWNER_CALLBACK
        check = VerificationRecord.objects.get(listing=sent)
        assert (check.checked_by, check.result) == (reviewer, "passed")
        assert audit_rows("listing.verify").get().actor == reviewer

    def test_a_paper_check_that_passed_names_the_paper(self, api, sent):
        level = {"level": "l2_document_checked", "result": "passed"}

        unnamed = api.post(home_url(sent, "check"), level, format="json")
        named = api.post(
            home_url(sent, "check"), {**level, "document_type": "e_khata"}, format="json"
        )

        assert (unnamed.status_code, unnamed.json()["error"]) == (400, "invalid")
        assert named.status_code == 200
        sent.refresh_from_db()
        assert sent.verification_level == VerificationLevel.DOCUMENT_CHECKED

    def test_a_check_with_a_made_up_level(self, api, sent):
        response = api.post(
            home_url(sent, "check"), {"level": "l9", "result": "passed"}, format="json"
        )

        assert (response.status_code, response.json()["fields"]) == (
            400,
            {"level": "invalid_choice"},
        )

    def test_no_check_on_a_closed_home(self, api, sent):
        api.post(home_url(sent, "reject"), {"reason": "other"}, format="json")

        response = api.post(
            home_url(sent, "check"),
            {"level": "l1_owner_callback", "result": "passed"},
            format="json",
        )

        assert (response.status_code, response.json()["error"]) == (409, "closed")


# --- Logged views: the owner's number, the board photo, the voice note ---------------------------


class TestOwnersNumber:
    def test_call_the_owner_shows_the_number_and_logs_who_saw_it(self, api, sent, reviewer):
        response = api.post(home_url(sent, "owner-phone"))

        assert response.json() == {"phone": sent.lister.phone}
        row = audit_rows("pii.view").get()
        assert (row.actor, row.target_type, row.target_id) == (
            reviewer,
            "listings.lister",
            str(sent.lister_id),
        )
        assert row.changes == {"fields": ["phone"], "listing": sent.public_id}
        assert sent.lister.phone[-10:] not in json.dumps(row.changes) + row.note

    def test_a_role_without_phones_is_refused_and_logged(self, sent):
        user = staff_with(*REVIEW_ONLY)

        response = client_for(user).post(home_url(sent, "owner-phone"))

        assert (response.status_code, response.json()["error"]) == (403, "no_role")
        assert audit_rows("pii.view_refused").get().actor == user
        assert not audit_rows("pii.view").exists()
        assert client_for(user).get(home_url(sent)).json()["can"]["call"] is False

    def test_a_home_without_a_number(self, api, area):
        # Only a draft can lack the owner's number (a database rule, listings/0001).
        listing = make_listing_in(
            PublicationState.DRAFT, home=make_home(locality=area), lister=None, media=False
        )

        response = api.post(home_url(listing, "owner-phone"))

        assert (response.status_code, response.json()["error"]) == (409, "no_lister")


class TestLoggedMedia:
    def test_the_voice_note_plays_through_the_logged_view(self, api, sent, reviewer):
        voice = make_media(sent, kind=MediaKind.VOICE_NOTE)

        response = api.post(home_url(sent, f"media/{voice.public_id}/voice"))

        assert response.status_code == 200
        assert f"/private/derived/{voice.public_id}/voice.m4a" in response.json()["url"]
        row = audit_rows("media.view_voice").get()
        assert (row.actor, row.target_id, row.changes) == (
            reviewer,
            str(voice.pk),
            {"listing": sent.public_id},
        )

    def test_the_board_photo_opens_through_the_logged_view(self, api, sent):
        board = sent.media.get(kind=MediaKind.BOARD_PHOTO)

        response = api.post(home_url(sent, f"media/{board.public_id}/board"))

        assert f"/private/derived/{board.public_id}/display.webp" in response.json()["url"]
        assert audit_rows("media.view_board").count() == 1

    @pytest.mark.parametrize(
        ("kind", "what"),
        [
            (MediaKind.PHOTO, "board"),
            (MediaKind.VOICE_NOTE, "board"),
            (MediaKind.BOARD_PHOTO, "voice"),
            (MediaKind.BOARD_PHOTO, "original"),
            (MediaKind.VOICE_NOTE, "original"),
        ],
    )
    def test_only_the_board_photo_and_voice_notes(self, api, sent, kind, what):
        item = sent.media.filter(kind=kind).first() or make_media(sent, kind=kind)

        response = api.post(home_url(sent, f"media/{item.public_id}/{what}"))

        assert (response.status_code, response.json()["error"]) == (404, "not_found")
        assert not AuditLog.objects.filter(action__startswith="media.view").exists()

    def test_a_file_of_another_home(self, api, area, team, sent):
        other = sent_home(area, team, point=Point(77.6450, 12.9150, srid=4326))
        board = other.media.get(kind=MediaKind.BOARD_PHOTO)

        response = api.post(home_url(sent, f"media/{board.public_id}/board"))

        assert response.status_code == 404

    def test_a_role_without_private_files_is_refused_and_logged(self, sent):
        user = staff_with(*REVIEW_ONLY)
        board = sent.media.get(kind=MediaKind.BOARD_PHOTO)

        response = client_for(user).post(home_url(sent, f"media/{board.public_id}/board"))

        assert (response.status_code, response.json()["error"]) == (403, "no_role")
        assert audit_rows("media.view_board_refused").get().actor == user


class TestLifecycleRolesStayInCharge:
    """The screen adds no rights: a member with only the review permissions still can't do
    what the lifecycle keeps for other roles."""

    def test_rented_needs_the_availability_permission(self, sent):
        user = staff_with(*REVIEW_ONLY)

        response = client_for(user).post(home_url(sent, "rented"))

        assert (response.status_code, response.json()["error"]) == (403, "no_role")

    def test_a_check_needs_the_verification_permission(self, sent):
        user = staff_with(*REVIEW_ONLY)

        response = client_for(user).post(
            home_url(sent, "check"),
            {"level": "l1_owner_callback", "result": "passed"},
            format="json",
        )

        assert (response.status_code, response.json()["error"]) == (403, "no_role")

    def test_field_team_staff_cannot_approve_by_any_door(self, sent):
        member = make_staff(FIELD_TEAM)

        response = client_for(member).post(home_url(sent, "approve"))

        assert response.status_code == 403
        sent.refresh_from_db()
        assert sent.publication_state == PublicationState.SUBMITTED


def test_the_exact_pin_never_leaves_the_server(api, sent):
    """Neither the queue nor the home carries coordinates (ADR-0005)."""
    text = (
        api.get("/api/v1/review/queue").content.decode() + api.get(home_url(sent)).content.decode()
    )

    assert str(HSR_POINT.y) not in text
    assert str(HSR_POINT.x) not in text
