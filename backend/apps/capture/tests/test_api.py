"""Team API for the field app (ADR-0007 §2.3, task P3-I13)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core import storage
from apps.core.models import AuditLog
from apps.listings import lifecycle
from apps.listings.models import AvailabilityEvent, Home, Lister, Listing, PublicationState
from apps.listings.tests.factories import make_locality
from apps.media import pipeline
from apps.media.models import ListingMedia, MediaKind, MediaStatus
from apps.media.tests.factories import make_media
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.ops.tests.factories import make_staff
from apps.privacy.models import ConsentRecord

pytestmark = pytest.mark.django_db

INSIDE = {"lat": 12.9116, "lng": 77.6387, "accuracy_m": 8}  # HSR Layout (test data)
OUTSIDE = {"lat": 13.0827, "lng": 80.2707}  # Chennai: outside every area we cover
BASICS = {"location": INSIDE, "home": {"bhk": "2bhk", "home_type": "house_portion"}}


@pytest.fixture
def area():
    box = Polygon.from_bbox((77.63, 12.90, 77.65, 12.92))
    return make_locality(
        name="HSR Sector 2", slug="hsr-sector-2", boundary=MultiPolygon(box, srid=4326)
    )


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_login(user)
    return client


@pytest.fixture
def team():
    return make_staff(FIELD_TEAM)


@pytest.fixture
def api(team):
    return client_for(team)


def url(ref, action: str = "") -> str:
    return f"/api/v1/team/drafts/{ref}" + (f"/{action}" if action else "")


def put(client, ref, body):
    return client.put(url(ref), body, format="json")


def post(client, ref, action, body=None):
    return client.post(url(ref, action), body or {}, format="json")


def new_draft(client, **extra) -> uuid.UUID:
    ref = uuid.uuid4()
    response = put(client, ref, {**BASICS, **extra})
    assert response.status_code == 201, response.json()
    return ref


class TestCreate:
    def test_a_draft_needs_a_pin_a_size_and_a_type(self, api, area):
        response = put(api, uuid.uuid4(), {})

        assert response.status_code == 400
        assert response.json()["error"] == "invalid"
        assert response.json()["fields"] == {
            "location": "required",
            "home.bhk": "required",
            "home.home_type": "required",
        }
        assert not Listing.objects.exists()

    def test_the_first_answers_create_the_draft(self, api, team, area):
        ref = uuid.uuid4()

        response = put(api, ref, BASICS)

        assert response.status_code == 201
        listing = Listing.objects.get(client_ref=ref)
        assert response.json()["public_id"] == listing.public_id
        assert listing.publication_state == PublicationState.DRAFT
        assert listing.source == "to_let_board"
        assert listing.created_by == team
        assert listing.board_spotted_on == timezone.localdate()
        assert listing.home.locality == area  # found from the pin
        assert listing.home.location is not None
        assert response.json()["locality"] == {"slug": "hsr-sector-2", "name": "HSR Sector 2"}
        assert response.json()["location_set"] is True
        assert "12.9116" not in response.content.decode()  # never the exact pin
        assert response.json()["missing"][0] == {"code": "lister"}

    def test_the_same_answers_twice_change_nothing(self, api, area):
        ref = new_draft(api)

        again = put(api, ref, BASICS)

        assert again.status_code == 200
        assert Listing.objects.count() == 1
        assert Home.objects.count() == 1
        assert AuditLog.objects.filter(action__startswith="capture.").count() == 1  # create only

    def test_a_pin_outside_our_areas_is_refused(self, api, area):
        response = put(api, uuid.uuid4(), {**BASICS, "location": OUTSIDE})

        assert response.status_code == 400
        assert response.json()["error"] == "out_of_area"
        assert not Listing.objects.exists()
        assert not Home.objects.exists()


class TestAnswers:
    def test_unknown_stays_unknown_and_zero_means_none(self, api, area):
        ref = new_draft(api)

        put(
            api,
            ref,
            {
                "listing": {
                    "rent_amount": 22000,
                    "deposit_amount": None,
                    "maintenance_amount": 0,
                    "pets_allowed": None,
                }
            },
        )

        listing = Listing.objects.get(client_ref=ref)
        assert listing.rent_amount == 22000
        assert listing.deposit_amount is None  # "Ask owner" (D-25)
        assert listing.maintenance_amount == 0  # none
        assert listing.pets_allowed is None

    def test_no_limit_visit_times_and_the_note_are_kept(self, api, area):
        # F1-09 "No limit" = 0; F1-14 visit-time chips as codes; F1-19 the typed note (P3-I10).
        ref = new_draft(api)
        answers = {
            "max_occupants": 0,
            "viewing_times": ["evening", "weekends"],
            "field_note": "Water comes every 2 days.",
        }

        response = put(api, ref, {"listing": answers})

        assert response.status_code == 200, response.json()
        assert {k: response.json()["listing"][k] for k in answers} == answers
        listing = Listing.objects.get(client_ref=ref)
        assert (listing.max_occupants, listing.viewing_times) == (0, ["evening", "weekends"])
        assert listing.field_note == "Water comes every 2 days."

    def test_the_audit_says_the_note_changed_but_never_what_it_says(self, api, area):
        ref = new_draft(api)

        put(api, ref, {"listing": {"field_note": "Owner's son Ravi shows the home."}})

        row = AuditLog.objects.get(action="capture.update")
        assert row.changes == {"listing.field_note": [None, "note"]}
        assert "Ravi" not in json.dumps(row.changes)

    def test_a_visit_time_must_be_one_of_ours(self, api, area):
        ref = new_draft(api)

        response = put(api, ref, {"listing": {"viewing_times": ["midnight"]}})

        assert response.status_code == 400
        assert response.json()["fields"] == {"listing.viewing_times.0": "invalid_choice"}

    def test_answers_not_sent_stay_as_they_are(self, api, area):
        ref = new_draft(api, listing={"rent_amount": 22000})

        put(api, ref, {"listing": {"notice_period_months": 2}})

        listing = Listing.objects.get(client_ref=ref)
        assert listing.rent_amount == 22000
        assert listing.notice_period_months == 2

    def test_a_lease_has_no_separate_deposit(self, api, area):
        ref = new_draft(api, listing={"deposit_amount": 132000})

        refused = put(api, ref, {"listing": {"listing_type": "lease", "deposit_amount": 50000}})
        put(api, ref, {"listing": {"listing_type": "lease", "lease_amount": 500000}})

        assert refused.status_code == 400
        assert refused.json()["fields"] == {"listing.deposit_amount": "not_for_lease"}
        listing = Listing.objects.get(client_ref=ref)
        assert listing.lease_amount == 500000
        assert listing.deposit_amount is None  # the lease amount is the deposit

    def test_a_rent_listing_has_no_lease_amount(self, api, area):
        ref = new_draft(api)

        response = put(api, ref, {"listing": {"lease_amount": 500000}})

        assert response.status_code == 400
        assert response.json()["fields"] == {"listing.lease_amount": "not_for_rent"}

    def test_a_wrong_choice_inside_a_list_is_named(self, api, area):
        response = put(
            api,
            uuid.uuid4(),
            {**BASICS, "home": {**BASICS["home"], "water_sources": ["municipal", "lake"]}},
        )

        assert response.status_code == 400
        assert response.json()["fields"] == {"home.water_sources.1": "invalid_choice"}

    def test_typos_are_refused_with_field_codes(self, api, area):
        response = put(
            api,
            uuid.uuid4(),
            {
                "location": INSIDE,
                "home": {"bhk": "9bhk", "home_type": "house_portion"},
                "listing": {"rent_amount": 0, "max_occupants": 99},
            },
        )

        assert response.status_code == 400
        assert response.json()["fields"] == {
            "home.bhk": "invalid_choice",
            "listing.rent_amount": "min_value",
            "listing.max_occupants": "max_value",
        }


class TestOwner:
    def test_the_number_is_saved_and_shown_masked(self, api, area):
        ref = uuid.uuid4()

        response = put(
            api,
            ref,
            {
                **BASICS,
                "lister": {
                    "phone": "098765 43210",
                    "role": "owner",
                    "name": "Ramesh",
                    "preferred_language": "kn",
                },
            },
        )

        lister = Listing.objects.get(client_ref=ref).lister
        assert lister.phone == "+919876543210"
        assert lister.preferred_language == "kn"
        assert response.json()["lister"]["phone"] == "+91 ••••••3210"
        assert "9876543210" not in response.content.decode()

    def test_one_number_is_one_lister(self, api, area):
        new_draft(api, lister={"phone": "98765 43210"})
        ref = new_draft(api, lister={"phone": "+91-98765-43210", "name": "Ramesh"})

        assert Lister.objects.count() == 1
        assert Listing.objects.get(client_ref=ref).lister.display_name == "Ramesh"

    def test_the_role_alone_needs_a_number_first(self, api, area):
        response = put(api, uuid.uuid4(), {**BASICS, "lister": {"role": "broker"}})

        assert response.status_code == 400
        assert response.json()["fields"] == {"lister.phone": "required"}

    def test_the_role_can_change_without_the_number(self, api, area):
        ref = new_draft(api, lister={"phone": "98765 43210", "role": "owner"})

        put(api, ref, {"lister": {"role": "broker"}})

        assert Listing.objects.get(client_ref=ref).lister_role == "broker"

    def test_a_wrong_number_is_refused(self, api, area):
        response = put(api, uuid.uuid4(), {**BASICS, "lister": {"phone": "12345"}})

        assert response.status_code == 400
        assert response.json()["fields"] == {"lister.phone": "invalid_phone"}

    def test_the_audit_never_holds_the_number_or_the_pin(self, api, area):
        ref = new_draft(api, lister={"phone": "98765 43210"})

        put(api, ref, {"location": {"lat": 12.9120, "lng": 77.6390}})

        rows = AuditLog.objects.filter(action__startswith="capture.")
        text = json.dumps([row.changes for row in rows])
        assert "98765" not in text
        assert "43210" not in text
        assert "12.91" not in text
        assert "77.63" not in text
        assert rows.get(action="capture.update").changes == {"home.location": ["pin", "pin"]}


# After draft the database wants a lister and the rent (D-28), so these drafts have both.
COMPLETE = {"lister": {"phone": "98765 43210"}, "listing": {"rent_amount": 22000}}


class TestAfterSend:
    def test_no_changes_after_send(self, api, area):
        ref = new_draft(api, **COMPLETE)
        Listing.objects.filter(client_ref=ref).update(publication_state=PublicationState.SUBMITTED)

        response = put(api, ref, {"listing": {"rent_amount": 1}})

        assert response.status_code == 409
        assert response.json()["error"] == "not_editable"

    def test_a_draft_sent_back_can_be_changed_again(self, api, area):
        ref = new_draft(api, **COMPLETE)
        Listing.objects.filter(client_ref=ref).update(
            publication_state=PublicationState.NEEDS_CORRECTION
        )

        response = put(api, ref, {"listing": {"rent_amount": 21000}})

        assert response.status_code == 200
        assert Listing.objects.get(client_ref=ref).rent_amount == 21000


class TestWhoMayUseIt:
    def test_a_reviewer_cannot_capture(self, area):
        response = put(client_for(make_staff(REVIEWER)), uuid.uuid4(), BASICS)

        assert response.status_code == 403
        assert response.json()["error"] == "no_role"

    def test_a_seeker_account_is_refused(self, area, django_user_model):
        seeker = django_user_model.objects.create_user(username="seeker", password="x" * 12)

        response = put(client_for(seeker), uuid.uuid4(), BASICS)

        assert response.status_code == 403
        assert response.json()["error"] == "no_role"

    def test_without_login_nothing_happens(self, area):
        response = put(APIClient(), uuid.uuid4(), BASICS)

        assert response.status_code == 403
        assert response.json()["error"] == "not_authenticated"
        assert not Listing.objects.exists()

    def test_changes_need_the_csrf_token(self, team, area):
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(team)

        response = put(client, uuid.uuid4(), BASICS)

        assert response.status_code == 403
        assert not Listing.objects.exists()


class TestPermissions:
    def test_each_permission_is_recorded_once(self, api, team, area):
        ref = new_draft(api, lister={"phone": "98765 43210"})

        first = post(api, ref, "consents", {"purpose": "contact_call", "granted": True})
        again = post(api, ref, "consents", {"purpose": "contact_call", "granted": True})

        assert first.status_code == again.status_code == 200
        record = ConsentRecord.objects.get()
        assert record.purpose == "contact_call"
        assert record.method == "verbal_phone"
        assert record.recorded_by == team
        assert record.notice_version == "copy-deck-v1"
        assert record.listing.client_ref == ref
        assert again.json()["consents"]["contact_call"] is True
        assert again.json()["consents"]["contact_whatsapp"] is False

    def test_a_no_withdraws_an_earlier_yes(self, api, area):
        ref = new_draft(api, lister={"phone": "98765 43210"})
        post(api, ref, "consents", {"purpose": "contact_whatsapp", "granted": True})

        response = post(api, ref, "consents", {"purpose": "contact_whatsapp", "granted": False})

        assert response.json()["consents"]["contact_whatsapp"] is False
        record = ConsentRecord.objects.get()  # kept as proof
        assert record.withdrawn_at is not None

    def test_a_no_without_an_earlier_yes_records_nothing(self, api, area):
        ref = new_draft(api, lister={"phone": "98765 43210"})

        response = post(api, ref, "consents", {"purpose": "media_capture", "granted": False})

        assert response.status_code == 200
        assert not ConsentRecord.objects.exists()
        assert not AuditLog.objects.filter(action="capture.consent").exists()

    def test_the_weekly_whatsapp_check_is_its_own_permission(self, api, area):
        ref = new_draft(api, lister={"phone": "98765 43210"})

        response = post(api, ref, "consents", {"purpose": "owner_updates", "granted": True})

        assert response.json()["consents"]["owner_updates"] is True
        assert response.json()["consents"]["contact_whatsapp"] is False

    def test_permissions_need_the_owner_number_first(self, api, area):
        ref = new_draft(api)

        response = post(api, ref, "consents", {"purpose": "contact_call", "granted": True})

        assert response.status_code == 409
        assert response.json()["error"] == "no_lister"

    def test_only_the_capture_permissions(self, api, area):
        ref = new_draft(api, lister={"phone": "98765 43210"})

        response = post(api, ref, "consents", {"purpose": "privacy_notice", "granted": True})

        assert response.status_code == 400
        assert response.json()["fields"] == {"purpose": "invalid_choice"}


class TestAvailability:
    def test_the_owners_answer_from_the_call_is_recorded_once(self, api, area):
        ref = new_draft(api)
        body = {
            "state": "available_from",
            "available_from": str(timezone.localdate() + timedelta(days=26)),
            "occurred_at": (timezone.now() - timedelta(minutes=5)).isoformat(),
        }

        first = post(api, ref, "availability", body)
        again = post(api, ref, "availability", body)

        assert first.status_code == again.status_code == 200
        listing = Listing.objects.get(client_ref=ref)
        assert listing.availability_state == "available_from"
        assert listing.last_confirmed_source == "owner_call"
        assert AvailabilityEvent.objects.filter(listing=listing).count() == 1

    def test_a_date_in_the_past_is_refused(self, api, area):
        ref = new_draft(api)
        body = {
            "state": "available_from",
            "available_from": str(timezone.localdate() - timedelta(days=1)),
            "occurred_at": timezone.now().isoformat(),
        }

        response = post(api, ref, "availability", body)

        assert response.status_code == 400
        assert response.json()["error"] == "bad_date"


class TestSend:
    def test_send_says_what_is_still_needed(self, api, area):
        ref = new_draft(api)

        response = post(api, ref, "submit")

        assert response.status_code == 409
        assert response.json()["error"] == "incomplete"
        assert response.json()["missing"] == [
            {"code": "lister"},
            {"code": "rent_amount"},
            {"code": "availability"},
            {"code": "board_photo"},
            {"code": "photos", "count": 3},
        ]

    def test_a_complete_draft_is_sent_and_sending_again_is_fine(self, api, area):
        ref = new_draft(api, lister={"phone": "98765 43210"}, listing={"rent_amount": 22000})
        listing = Listing.objects.get(client_ref=ref)
        post(api, ref, "consents", {"purpose": "media_capture", "granted": True})
        post(api, ref, "availability", {"state": "available_now", "occurred_at": timezone.now()})
        make_media(listing, kind=MediaKind.BOARD_PHOTO)
        for _ in range(3):
            make_media(listing)

        first = post(api, ref, "submit")
        again = post(api, ref, "submit")

        assert first.status_code == again.status_code == 200
        assert again.json()["publication_state"] == "submitted"
        assert again.json()["missing"] == []
        assert again.json()["editable"] is False

    def test_a_brokers_home_goes_only_with_its_fee_and_none_is_a_fee(self, api, area):
        # D-47 (P4-I13): the phone asks the fee as a required question; the server checks too.
        lister = {"phone": "98765 43210", "role": "broker"}
        ref = new_draft(api, lister=lister, listing={"rent_amount": 22000})
        listing = Listing.objects.get(client_ref=ref)
        post(api, ref, "consents", {"purpose": "media_capture", "granted": True})
        post(api, ref, "availability", {"state": "available_now", "occurred_at": timezone.now()})
        make_media(listing, kind=MediaKind.BOARD_PHOTO)
        for _ in range(3):
            make_media(listing)

        without = post(api, ref, "submit")
        put(api, ref, {"listing": {"brokerage_amount": 0}})
        sent = post(api, ref, "submit")

        assert without.status_code == 409
        assert without.json()["missing"] == [{"code": "broker_fee"}]
        assert sent.status_code == 200
        assert sent.json()["publication_state"] == "submitted"


class TestMyHomes:
    def test_the_list_shows_only_my_homes(self, api, area):
        ref = new_draft(api)
        new_draft(client_for(make_staff(FIELD_TEAM)))

        response = api.get("/api/v1/team/drafts")

        assert response.status_code == 200
        assert [draft["client_ref"] for draft in response.json()["drafts"]] == [str(ref)]

    def test_one_draft_and_an_unknown_one(self, api, area):
        ref = new_draft(api)

        found = api.get(url(ref))
        unknown = api.get(url(uuid.uuid4()))

        assert found.json()["client_ref"] == str(ref)
        assert unknown.status_code == 404
        assert unknown.json()["error"] == "not_found"


def sent_home(api) -> tuple[uuid.UUID, Listing]:
    """A complete draft sent to review through the team API."""
    ref = new_draft(api, **COMPLETE)
    listing = Listing.objects.get(client_ref=ref)
    post(api, ref, "consents", {"purpose": "media_capture", "granted": True})
    post(api, ref, "availability", {"state": "available_now", "occurred_at": timezone.now()})
    make_media(listing, kind=MediaKind.BOARD_PHOTO)
    for _ in range(3):
        make_media(listing)
    assert post(api, ref, "submit").status_code == 200
    return ref, listing


def send_back(listing: Listing, reviewer, reason: str, note: str) -> None:
    listing.refresh_from_db()
    if listing.publication_state == PublicationState.SUBMITTED:
        lifecycle.start_review(listing, by=reviewer)
    lifecycle.request_correction(listing, by=reviewer, reason=reason, note=note)


class TestSentBack:
    """P3-I16: the reviewer's words from Send back reach the teammate's phone."""

    def test_a_home_sent_back_carries_the_reviewers_words(self, api, area):
        ref, listing = sent_home(api)
        send_back(listing, make_staff(REVIEWER), "media_problem", "Take the bedroom photo again.")

        draft = api.get("/api/v1/team/drafts").json()["drafts"][0]

        assert draft["publication_state"] == "needs_correction"
        assert draft["fix"] == {
            "reason": "media_problem",
            "note": "Take the bedroom photo again.",
            "voice": False,
        }
        assert api.get(url(ref)).json()["fix"] == draft["fix"]

    def test_only_the_reason_and_the_words_leave_the_server(self, api, area):
        _ref, listing = sent_home(api)
        reviewer = make_staff(REVIEWER, first_name="Asha")
        send_back(listing, reviewer, "wording", "Remove the line about caste.")

        text = json.dumps(api.get("/api/v1/team/drafts").json())

        assert "Asha" not in text
        assert reviewer.username not in text
        assert 'publication_state": [' not in text  # no audit "changes"

    def test_the_latest_send_back_counts(self, api, area):
        ref, listing = sent_home(api)
        reviewer = make_staff(REVIEWER)
        send_back(listing, reviewer, "missing_details", "Ask about water.")
        assert post(api, ref, "submit").status_code == 200
        send_back(listing, reviewer, "price_or_terms", "Confirm the deposit.")

        fix = api.get(url(ref)).json()["fix"]

        assert fix == {"reason": "price_or_terms", "note": "Confirm the deposit.", "voice": False}

    def test_sent_again_the_words_are_gone(self, api, area):
        ref, listing = sent_home(api)
        send_back(listing, make_staff(REVIEWER), "media_problem", "Retake the kitchen.")

        resent = post(api, ref, "submit")

        assert resent.json()["publication_state"] == "submitted"
        assert resent.json()["fix"] is None

    def test_a_send_back_without_words_still_says_why(self, api, area):
        ref, listing = sent_home(api)
        send_back(listing, make_staff(REVIEWER), "other", "")

        assert api.get(url(ref)).json()["fix"] == {"reason": "other", "note": "", "voice": False}


def spoken_send_back(listing: Listing, reviewer, *, note: str = "", **media) -> ListingMedia:
    """A Send back with the reviewer's spoken note (P3-I17), as the review screen does it."""
    spoken = make_media(listing, kind=MediaKind.REVIEW_NOTE, uploaded_by=reviewer, **media)
    listing.refresh_from_db()
    if listing.publication_state == PublicationState.SUBMITTED:
        lifecycle.start_review(listing, by=reviewer)
    lifecycle.request_correction(
        listing, by=reviewer, reason="media_problem", note=note, voice_note=spoken.public_id
    )
    return spoken


class TestSpokenNote:
    """P3-I17: the teammate who captured a sent-back home hears the reviewer's spoken note,
    through a narrow rule (the field team has no private-media permission), each listen logged."""

    def test_the_draft_says_there_is_one(self, api, area):
        ref, listing = sent_home(api)
        spoken_send_back(listing, make_staff(REVIEWER))

        fix = api.get(url(ref)).json()["fix"]

        assert fix == {"reason": "media_problem", "note": "", "voice": True}
        assert "review_note" not in json.dumps(api.get("/api/v1/team/drafts").json())

    def test_the_teammate_hears_it_and_the_listen_is_logged(self, api, team, area, monkeypatch):
        ref, listing = sent_home(api)
        spoken = spoken_send_back(listing, make_staff(REVIEWER))
        monkeypatch.setattr(
            pipeline, "view_urls", lambda media: {"voice": f"https://storage/{media.public_id}"}
        )

        response = post(api, ref, "fix-voice")

        assert response.status_code == 200
        assert response.json() == {"url": f"https://storage/{spoken.public_id}"}
        assert "no-store" in response["Cache-Control"]
        row = AuditLog.objects.get(action="media.view_review_note")
        assert (row.actor, row.target_id) == (team, str(spoken.pk))
        assert row.changes == {"listing": listing.public_id}

    def test_another_teammate_gets_nothing(self, api, area):
        ref, listing = sent_home(api)
        spoken_send_back(listing, make_staff(REVIEWER))
        other = client_for(make_staff(FIELD_TEAM))

        response = post(other, ref, "fix-voice")

        assert (response.status_code, response.json()["error"]) == (404, "not_found")
        assert not AuditLog.objects.filter(action="media.view_review_note").exists()

    def test_once_sent_again_the_note_no_longer_plays(self, api, area):
        ref, listing = sent_home(api)
        spoken_send_back(listing, make_staff(REVIEWER))
        assert post(api, ref, "submit").status_code == 200

        response = post(api, ref, "fix-voice")

        assert (response.status_code, response.json()["error"]) == (404, "not_found")

    def test_only_the_note_of_the_last_send_back_plays(self, api, area):
        ref, listing = sent_home(api)
        reviewer = make_staff(REVIEWER)
        spoken_send_back(listing, reviewer)
        assert post(api, ref, "submit").status_code == 200
        send_back(listing, reviewer, "wording", "Fix the title.")  # typed only, this time

        assert api.get(url(ref)).json()["fix"]["voice"] is False
        assert post(api, ref, "fix-voice").status_code == 404

    def test_a_note_still_being_prepared_says_so(self, api, area):
        ref, listing = sent_home(api)
        spoken_send_back(listing, make_staff(REVIEWER), status=MediaStatus.PROCESSING)

        response = post(api, ref, "fix-voice")

        assert (response.status_code, response.json()["error"]) == (409, "voice_not_ready")
        assert not AuditLog.objects.filter(action="media.view_review_note").exists()

    def test_a_note_that_failed_is_not_offered(self, api, area):
        ref, listing = sent_home(api)
        spoken_send_back(
            listing, make_staff(REVIEWER), status=MediaStatus.FAILED, failure_code="no_audio"
        )

        assert api.get(url(ref)).json()["fix"]["voice"] is False


@pytest.fixture
def fake_links(monkeypatch):
    """Storage links without a storage: which copy, and the cache rule, readable in the link."""

    def link(key, *, expires, cache_control=None):
        return f"https://storage.example/{key}?cache={cache_control}"

    monkeypatch.setattr(storage, "presigned_download_url", link)


def own_views():
    return AuditLog.objects.filter(action="media.view_own_capture").order_by("pk")


class TestServerMedia:
    """P3-I18: a home reopened on the phone (sent back, or on a new phone) lists what our side
    has of it, codes only; the teammate who captured it gets the small pictures (and their own
    voice note) through a narrow rule, each link logged."""

    def test_a_sent_back_home_lists_its_files_without_links(self, api, area):
        ref, listing = sent_home(api)  # the board photo + 3 photos
        make_media(listing, kind=MediaKind.CLIP, status=MediaStatus.PROCESSING)
        make_media(listing, kind=MediaKind.VOICE_NOTE)
        make_media(listing, status=MediaStatus.AWAITING_UPLOAD)  # never finished: not listed
        make_media(listing, status=MediaStatus.FAILED, failure_code="corrupt")  # not listed
        spoken_send_back(listing, make_staff(REVIEWER))  # the reviewer's note: fix-voice only

        draft = api.get("/api/v1/team/drafts").json()["drafts"][0]

        assert [(m["kind"], m["status"]) for m in draft["media"]] == [
            ("board_photo", "ready"),
            ("photo", "ready"),
            ("photo", "ready"),
            ("photo", "ready"),
            ("clip", "processing"),
            ("voice_note", "ready"),
        ]
        voice = draft["media"][-1]
        assert voice == {
            "id": voice["id"],
            "kind": "voice_note",
            "room": "",
            "room_number": None,
            "status": "ready",
            "duration_seconds": 20.0,
        }
        assert "http" not in json.dumps(draft["media"])  # pictures come only through media-links
        assert api.get(url(ref)).json()["media"] == draft["media"]

    def test_a_sent_home_lists_nothing(self, api, area):
        ref, _listing = sent_home(api)

        assert post(api, ref, "submit").json()["media"] == []
        assert api.get(url(ref)).json()["media"] == []

    def test_the_teammate_gets_small_pictures_and_the_voice_note_each_link_logged(
        self, api, team, area, fake_links
    ):
        ref, listing = sent_home(api)
        make_media(listing, kind=MediaKind.VOICE_NOTE)
        send_back(listing, make_staff(REVIEWER), "media_problem", "Retake the bedroom.")
        items = list(listing.media.order_by("position", "pk"))  # board, 3 photos, voice note

        response = post(api, ref, "media-links", {"media": [m.public_id for m in items]})

        assert response.status_code == 200, response.json()
        assert "no-store" in response["Cache-Control"]
        copies = {m.public_id: "voice" if m.kind == "voice_note" else "thumb" for m in items}
        names = {"voice": "voice.m4a", "thumb": "thumb.webp"}
        assert response.json() == {
            "links": {
                m.public_id: f"https://storage.example/{m.variant_key(names[copies[m.public_id]])}"
                "?cache=private, no-store"
                for m in items
            },
            "expires_in": 3600,
        }
        assert [(r.actor, r.target_id, r.changes) for r in own_views()] == [
            (team, str(m.pk), {"listing": listing.public_id, "copy": copies[m.public_id]})
            for m in items
        ]

    def test_never_the_big_copy_or_the_file_as_taken(self, api, area, fake_links):
        ref, listing = sent_home(api)
        clip = make_media(listing, kind=MediaKind.CLIP)
        send_back(listing, make_staff(REVIEWER), "media_problem", "")
        board = listing.media.get(kind=MediaKind.BOARD_PHOTO)

        links = post(api, ref, "media-links", {"media": [board.public_id, clip.public_id]})

        text = json.dumps(links.json())
        assert "thumb.webp" in text
        for other in ("display.webp", "clip.mp4", "originals/", "voice.m4a"):
            assert other not in text

    def test_only_the_files_asked_for_and_only_this_homes(self, api, area, fake_links):
        ref, listing = sent_home(api)
        reviewer = make_staff(REVIEWER)
        spoken = spoken_send_back(listing, reviewer)
        photo = listing.media.filter(kind=MediaKind.PHOTO).first()
        _other_ref, other_home = sent_home(api)
        elsewhere = other_home.media.filter(kind=MediaKind.PHOTO).first()

        response = post(
            api,
            ref,
            "media-links",
            {"media": [photo.public_id, spoken.public_id, elsewhere.public_id, "nosuchitem0"]},
        )

        assert list(response.json()["links"]) == [photo.public_id]
        assert [r.target_id for r in own_views()] == [str(photo.pk)]

    def test_a_file_not_ready_gets_no_link_and_no_log(self, api, area, fake_links):
        ref, listing = sent_home(api)
        clip = make_media(listing, kind=MediaKind.CLIP, status=MediaStatus.PROCESSING)
        send_back(listing, make_staff(REVIEWER), "media_problem", "")

        response = post(api, ref, "media-links", {"media": [clip.public_id]})

        assert response.status_code == 200
        assert response.json()["links"] == {}
        assert not own_views().exists()

    def test_another_teammate_gets_nothing(self, api, area, fake_links):
        ref, listing = sent_home(api)
        send_back(listing, make_staff(REVIEWER), "media_problem", "")
        photo = listing.media.filter(kind=MediaKind.PHOTO).first()
        other = client_for(make_staff(FIELD_TEAM))

        response = post(other, ref, "media-links", {"media": [photo.public_id]})

        assert (response.status_code, response.json()["error"]) == (404, "not_found")
        assert not own_views().exists()

    def test_once_sent_again_no_links(self, api, area, fake_links):
        ref, listing = sent_home(api)
        photo = listing.media.filter(kind=MediaKind.PHOTO).first()

        response = post(api, ref, "media-links", {"media": [photo.public_id]})

        assert (response.status_code, response.json()["error"]) == (409, "not_editable")
        assert not own_views().exists()

    def test_a_draft_never_sent_works_on_a_new_phone_too(self, api, area, fake_links):
        ref = new_draft(api, **COMPLETE)
        listing = Listing.objects.get(client_ref=ref)
        board = make_media(listing, kind=MediaKind.BOARD_PHOTO)

        draft = api.get(url(ref)).json()
        response = post(api, ref, "media-links", {"media": [board.public_id]})

        assert [m["id"] for m in draft["media"]] == [board.public_id]
        assert list(response.json()["links"]) == [board.public_id]

    @pytest.mark.parametrize("body", [{}, {"media": []}, {"media": ["x" * 13]}])
    def test_what_to_link_must_be_named(self, api, area, body):
        ref = new_draft(api)

        response = post(api, ref, "media-links", body)

        assert (response.status_code, response.json()["error"]) == (400, "invalid")
