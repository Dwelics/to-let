"""The ops console pages (apps/ops/console.py + the admin classes that use it)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.contrib.gis.geos import Point
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AppSession, RevokeReason
from apps.core.models import AuditLog
from apps.listings.models import Home, Lister, Listing, PublicationState, StateReason
from apps.listings.tests.factories import make_home, make_lister, make_listing_in
from apps.media.models import MediaKind
from apps.media.tests.factories import make_media
from apps.ops.models import VerificationRecord
from apps.ops.review import buttons
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN, REVIEWER
from apps.ops.tests.factories import make_staff

pytestmark = pytest.mark.django_db

PHONE = "+919876501234"
ADDRESS = "No. 12, 27th Main, 1st Sector, HSR Layout"


def client_for(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def page(client, model, pk, **query) -> str:
    url = reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_change", args=[pk])
    if query:
        url += "?" + "&".join(f"{k}={v}" for k, v in query.items())
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def views(action: str) -> list[AuditLog]:
    return list(AuditLog.objects.filter(action=action).order_by("pk"))


class TestHiddenPersonalData:
    def test_a_phone_is_hidden_until_show_and_the_show_is_logged(self):
        lister = make_lister(phone=PHONE)
        staff = make_staff(FIELD_TEAM)
        client = client_for(staff)

        hidden = page(client, Lister, lister.pk)
        assert "98765" not in hidden  # not even part of the number
        assert "+91 ••••••1234" in hidden  # the masked form
        assert "?reveal=phone" in hidden
        assert not views("pii.view")

        shown = page(client, Lister, lister.pk, reveal="phone")
        assert PHONE in shown
        (log,) = views("pii.view")
        assert (log.actor, log.target_type, log.target_id) == (
            staff,
            "listings.lister",
            str(lister.pk),
        )
        assert log.changes == {"fields": ["phone"]}
        assert PHONE not in str(log.changes) + log.note  # who, what, when: never the value

    def test_without_the_permission_show_is_refused_and_logged(self):
        lister = make_lister(phone=PHONE)
        staff = make_staff()  # staff, but no role at all
        staff.user_permissions.add(*_perms("view_lister"))
        client = client_for(staff)

        content = page(client, Lister, lister.pk, reveal="phone")

        assert PHONE not in content
        assert "Your staff role can&#x27;t see: phone." in content
        (log,) = views("pii.view_refused")
        assert log.changes == {"fields": ["phone"]}
        assert not views("pii.view")

    def test_a_hidden_phone_cannot_be_changed_by_a_crafted_post(self):
        lister = make_lister(phone=PHONE, display_name="Ravi")
        client = client_for(make_staff(FIELD_TEAM))
        url = reverse("admin:listings_lister_change", args=[lister.pk])

        response = client.post(
            url, {"display_name": "Ravi K", "phone": "9000000000", "preferred_language": "en"}
        )

        assert response.status_code == 302
        lister.refresh_from_db()
        assert (lister.display_name, lister.phone) == ("Ravi K", PHONE)

    def test_after_show_the_phone_can_be_corrected(self):
        lister = make_lister(phone=PHONE)
        client = client_for(make_staff(FIELD_TEAM))
        url = reverse("admin:listings_lister_change", args=[lister.pk]) + "?reveal=phone"

        response = client.post(url, {"phone": "9000000000", "preferred_language": "en"})

        assert response.status_code == 302
        lister.refresh_from_db()
        assert lister.phone == "+919000000000"

    def test_the_add_form_asks_for_the_phone_without_logging_a_view(self):
        client = client_for(make_staff(FIELD_TEAM))

        content = client.get(reverse("admin:listings_lister_add")).content.decode()

        assert 'name="phone"' in content
        assert not AuditLog.objects.exists()

    def test_a_homes_address_and_pin_are_hidden_until_shown(self):
        home = make_home(address=ADDRESS, location=Point(77.6387, 12.9116, srid=4326))
        client = client_for(make_staff(REVIEWER))  # reviewers may look, not edit

        hidden = page(client, Home, home.pk)
        assert "27th Main" not in hidden
        assert "77.6387" not in hidden  # no exact pin, not even as text
        assert "public area: 12.91275, 77.64075" in hidden

        shown = page(client, Home, home.pk, reveal="address,location")
        assert "27th Main" in shown
        assert "77.6387" in shown
        assert views("pii.view")[-1].changes == {"fields": ["address", "location"]}

    def test_the_field_team_gets_the_map_to_move_a_pin_only_after_show(self):
        home = make_home(location=Point(77.6387, 12.9116, srid=4326))
        client = client_for(make_staff(FIELD_TEAM))

        assert 'name="location"' not in page(client, Home, home.pk)
        assert 'name="location"' in page(client, Home, home.pk, reveal="location")

    def test_a_users_phone_is_hidden_too(self, django_user_model):
        person = django_user_model.objects.create_user(username="seeker-1", phone=PHONE)
        client = client_for(make_staff(OPS_ADMIN))

        assert PHONE not in page(client, django_user_model, person.pk)
        assert PHONE in page(client, django_user_model, person.pk, reveal="phone")


def _perms(*codenames):
    return Permission.objects.filter(codename__in=codenames)


class TestPrivateMedia:
    @pytest.fixture
    def listing(self):
        return make_listing_in(PublicationState.IN_REVIEW)

    def url(self, media, what):
        return reverse(
            "admin:listings_listing_media", args=[media.listing_id, media.public_id, what]
        )

    def test_the_listing_page_has_no_direct_link_to_originals_or_the_board(self, listing):
        content = page(client_for(make_staff(REVIEWER)), Listing, listing.pk)
        board = listing.media.get(kind=MediaKind.BOARD_PHOTO)

        assert "private/originals/" not in content
        assert "private/derived/" not in content  # no board thumbnail on the page
        assert self.url(board, "board") in content

    def test_opening_an_original_is_logged_then_redirected(self, listing):
        reviewer = make_staff(REVIEWER)
        photo = listing.media.filter(kind=MediaKind.PHOTO).first()

        response = client_for(reviewer).get(self.url(photo, "original"))

        assert response.status_code == 302
        assert f"private/originals/{photo.public_id}" in response["Location"]
        (log,) = views("media.view_original")
        assert (log.actor, log.target_id) == (reviewer, str(photo.pk))
        assert log.changes == {"listing": listing.public_id}

    def test_opening_the_board_photo_is_logged(self, listing):
        board = listing.media.get(kind=MediaKind.BOARD_PHOTO)

        response = client_for(make_staff(REVIEWER)).get(self.url(board, "board"))

        assert response.status_code == 302
        assert "private/derived/" in response["Location"]
        assert len(views("media.view_board")) == 1

    def test_the_field_team_may_not_open_private_media(self, listing):
        photo = listing.media.filter(kind=MediaKind.PHOTO).first()

        response = client_for(make_staff(FIELD_TEAM)).get(self.url(photo, "original"))

        assert response.status_code == 403
        assert len(views("media.view_original_refused")) == 1
        assert not views("media.view_original")

    def test_listening_to_a_voice_note_is_logged(self, listing):
        """P3-I14: a reviewer hears our teammate's note through a logged link to its copy."""
        note = make_media(listing, kind=MediaKind.VOICE_NOTE, duration_seconds=24.0)
        reviewer = make_staff(REVIEWER)
        content = page(client_for(reviewer), Listing, listing.pk)
        assert self.url(note, "voice") in content
        assert "listen (24 s)" in content
        assert "private/derived/" not in content  # no direct link on the page

        response = client_for(reviewer).get(self.url(note, "voice"))

        assert response.status_code == 302
        assert f"private/derived/{note.public_id}/voice.m4a" in response["Location"]
        (log,) = views("media.view_voice")
        assert (log.actor, log.target_id) == (reviewer, str(note.pk))

    def test_the_field_team_records_voice_notes_but_does_not_open_them_here(self, listing):
        note = make_media(listing, kind=MediaKind.VOICE_NOTE)

        response = client_for(make_staff(FIELD_TEAM)).get(self.url(note, "voice"))

        assert response.status_code == 403
        assert len(views("media.view_voice_refused")) == 1

    @pytest.mark.parametrize("what", ["board", "voice", "thumbnail"])
    def test_wrong_kinds_and_unknown_items_are_404(self, listing, what):
        photo = listing.media.filter(kind=MediaKind.PHOTO).first()
        client = client_for(make_staff(REVIEWER))

        assert client.get(self.url(photo, what)).status_code == 404
        missing = reverse("admin:listings_listing_media", args=[listing.pk, "nope", "original"])
        assert client.get(missing).status_code == 404


class TestReviewPanel:
    def test_the_field_team_sees_send_to_review_on_a_draft(self):
        listing = make_listing_in(PublicationState.DRAFT)

        content = page(client_for(make_staff(FIELD_TEAM)), Listing, listing.pk)

        assert "Review and status" in content
        assert "To-Let ops console" in content
        assert "Send to review" in content
        assert "Approve and publish" not in content
        assert "✅ Map pin set" in content

    def test_a_reviewer_sees_the_review_buttons_and_the_checks(self):
        listing = make_listing_in(PublicationState.IN_REVIEW)
        make_home(location=listing.home.location, bhk=listing.home.bhk)  # a likely duplicate

        content = page(client_for(make_staff(REVIEWER)), Listing, listing.pk)

        for label in ("Approve and publish", "Ask for a correction", "Reject", "Record check"):
            assert label in content
        assert "Send to review" not in content
        assert "Possible duplicate homes" in content

    def test_staff_without_a_role_see_no_buttons(self):
        listing = make_listing_in(PublicationState.IN_REVIEW)
        staff = make_staff()
        staff.user_permissions.add(*_perms("view_listing"))

        content = page(client_for(staff), Listing, listing.pk)

        assert "No actions for your role" in content
        assert "Record check" not in content

    def test_resume_is_not_offered_for_an_owners_own_pause(self):
        paused = make_listing_in(PublicationState.PAUSED, state_reason=StateReason.OWNER_REQUEST)
        held = make_listing_in(PublicationState.PAUSED, state_reason=StateReason.OPS_HOLD)
        client = client_for(make_staff(REVIEWER))

        assert ">Resume<" not in page(client, Listing, paused.pk)
        assert ">Resume<" in page(client, Listing, held.pk)

    def test_reason_lists_follow_the_role(self):
        listing = make_listing_in(PublicationState.PUBLISHED)

        field_team = page(client_for(make_staff(FIELD_TEAM)), Listing, listing.pk)
        ops_admin = page(client_for(make_staff(OPS_ADMIN)), Listing, listing.pk)

        assert 'value="owner_withdrew"' in field_team
        assert 'value="fraud"' not in field_team
        assert 'value="ops_hold"' not in field_team
        assert 'value="fraud"' in ops_admin
        assert 'value="ops_hold"' in ops_admin


class TestActions:
    def act(self, client, listing, action, **data):
        url = reverse("admin:listings_listing_action", args=[listing.pk, action])
        return client.post(url, {f"{action}-{k}": v for k, v in data.items()}, follow=True)

    def test_a_reviewer_approves_and_the_lifecycle_writes_the_history(self):
        listing = make_listing_in(PublicationState.IN_REVIEW)
        reviewer = make_staff(REVIEWER)

        response = self.act(client_for(reviewer), listing, "approve", note="All good")

        listing.refresh_from_db()
        assert listing.publication_state == PublicationState.PUBLISHED
        assert "Done: approve." in response.content.decode()
        log = AuditLog.objects.filter(action="listing.approve").get()
        assert (log.actor, log.note) == (reviewer, "All good")

    def test_a_correction_needs_a_reason(self):
        listing = make_listing_in(PublicationState.IN_REVIEW)
        client = client_for(make_staff(REVIEWER))

        refused = self.act(client, listing, "request_correction")
        listing.refresh_from_db()
        assert listing.publication_state == PublicationState.IN_REVIEW
        assert "Not done. reason: This field is required." in refused.content.decode()

        self.act(client, listing, "request_correction", reason=StateReason.MEDIA_PROBLEM)
        listing.refresh_from_db()
        assert listing.publication_state == PublicationState.NEEDS_CORRECTION

    def test_the_lifecycle_has_the_last_word(self):
        listing = make_listing_in(PublicationState.SUBMITTED)  # not in review yet

        response = self.act(client_for(make_staff(REVIEWER)), listing, "approve")

        assert (
            "Not done. Can&#x27;t approve a listing that is submitted." in response.content.decode()
        )

    def test_a_role_without_the_permission_is_refused_even_by_a_crafted_post(self):
        listing = make_listing_in(PublicationState.PUBLISHED)

        self.act(client_for(make_staff(FIELD_TEAM)), listing, "remove", reason=StateReason.FRAUD)

        listing.refresh_from_db()
        assert listing.publication_state == PublicationState.PUBLISHED

    def test_confirm_availability_with_a_date(self):
        listing = make_listing_in(PublicationState.PUBLISHED)
        when = timezone.localdate() + timedelta(days=10)
        client = client_for(make_staff(FIELD_TEAM))

        missing_date = self.act(
            client, listing, "confirm_availability", source="owner_call", state="available_from"
        )
        assert "Give the date for this state." in missing_date.content.decode()

        self.act(
            client,
            listing,
            "confirm_availability",
            source="owner_call",
            state="available_from",
            date=when.isoformat(),
        )
        listing.refresh_from_db()
        assert (listing.availability_state, listing.available_from) == ("available_from", when)

    def test_recording_a_verification_check(self):
        listing = make_listing_in(PublicationState.IN_REVIEW)

        self.act(
            client_for(make_staff(REVIEWER)),
            listing,
            "verify",
            level="l1_owner_callback",
            result="passed",
        )

        listing.refresh_from_db()
        assert listing.verification_level == "l1_owner_callback"
        assert VerificationRecord.objects.filter(listing=listing).count() == 1

    def test_get_unknown_actions_and_strangers(self):
        listing = make_listing_in(PublicationState.IN_REVIEW)
        client = client_for(make_staff(REVIEWER))
        url = reverse("admin:listings_listing_action", args=[listing.pk, "approve"])

        assert client.get(url).status_code == 405
        unknown = reverse("admin:listings_listing_action", args=[listing.pk, "explode"])
        assert client.post(unknown).status_code == 404
        no_view = make_staff()  # staff without any permission
        assert client_for(no_view).post(url).status_code == 403


class TestAppSessions:
    @pytest.fixture
    def person(self, django_user_model):
        person = django_user_model.objects.create_user(username="seeker-2")
        now = timezone.now()
        for n in range(2):
            AppSession.objects.create(
                user=person,
                access_token_hash=f"a{n}" * 32,
                access_expires_at=now + timedelta(hours=1),
                refresh_token_hash=f"r{n}" * 32,
                refresh_expires_at=now + timedelta(days=30),
            )
        return person

    def url(self, person):
        return reverse("admin:accounts_user_end_sessions", args=[person.pk])

    def test_an_ops_admin_ends_all_app_logins_and_it_is_logged(self, person, django_user_model):
        admin = make_staff(OPS_ADMIN)
        client = client_for(admin)

        content = page(client, django_user_model, person.pk)
        assert "End all app logins of this user" in content
        for session in person.app_sessions.all():  # the list of the user's app logins
            assert session.public_id in content

        assert client.post(self.url(person)).status_code == 302
        assert not person.app_sessions.filter(revoked_at__isnull=True).exists()
        assert set(person.app_sessions.values_list("revoke_reason", flat=True)) == {
            RevokeReason.STAFF
        }
        log = AuditLog.objects.get(action="user.end_app_sessions")
        assert (log.actor, log.changes) == (admin, {"sessions": 2})

    def test_others_may_not(self, person, django_user_model):
        reviewer = make_staff(REVIEWER)
        reviewer.user_permissions.add(*_perms("view_user"))
        client = client_for(reviewer)

        assert "End all app logins" not in page(client, django_user_model, person.pk)
        assert client.post(self.url(person)).status_code == 403
        assert client.get(self.url(person)).status_code == 405
        assert person.app_sessions.filter(revoked_at__isnull=True).count() == 2


class TestSuperuserGuard:
    def test_an_ops_admin_cannot_make_a_superuser_or_edit_one(self, django_user_model):
        client = client_for(make_staff(OPS_ADMIN))
        teammate = make_staff(FIELD_TEAM)
        boss = django_user_model.objects.create_superuser(username="boss", password="x" * 12)

        content = page(client, django_user_model, teammate.pk)
        assert 'name="groups"' in content  # roles are given by group
        assert 'name="is_superuser"' not in content
        assert 'name="user_permissions"' not in content

        url = reverse("admin:accounts_user_change", args=[boss.pk])
        response = client.post(url, {"username": "boss2"})
        assert response.status_code == 403
        boss.refresh_from_db()
        assert boss.username == "boss"


class TestReviewQueue:
    def test_it_lists_waiting_listings_oldest_first_for_reviewers_only(self):
        newer = make_listing_in(PublicationState.SUBMITTED)
        older = make_listing_in(PublicationState.IN_REVIEW)
        Listing.objects.filter(pk=older.pk).update(
            state_changed_at=timezone.now() - timedelta(days=2)
        )
        published = make_listing_in(PublicationState.PUBLISHED)
        url = reverse("admin:ops_reviewqueuelisting_changelist")

        content = client_for(make_staff(REVIEWER)).get(url).content.decode()
        assert content.index(older.public_id) < content.index(newer.public_id)
        assert published.public_id not in content

        assert client_for(make_staff(FIELD_TEAM)).get(url).status_code == 403


class TestMediaReview:
    def test_the_same_picture_on_another_home_is_shown(self):
        listing = make_listing_in(PublicationState.IN_REVIEW)
        other = make_listing_in(PublicationState.PUBLISHED)
        photo = listing.media.filter(kind=MediaKind.PHOTO).first()
        make_media(other, sha256=photo.sha256, phash=photo.phash)  # the very same file

        content = page(client_for(make_staff(REVIEWER)), Listing, listing.pk)

        assert "Same picture elsewhere" in content
        assert f">{other.public_id}</a> (0 bits)" in content

    def test_a_photo_still_processing_shows_only_its_original_link(self):
        listing = make_listing_in(PublicationState.DRAFT, media=False)
        waiting = make_media(listing, status="uploaded")

        content = page(client_for(make_staff(REVIEWER)), Listing, listing.pk)

        url = reverse(
            "admin:listings_listing_media", args=[listing.pk, waiting.public_id, "original"]
        )
        assert url in content
        assert "public/media/" not in content

    def test_a_home_without_a_pin_says_so(self):
        home = make_home(location=None)

        content = page(client_for(make_staff(REVIEWER)), Home, home.pk)

        assert "not set · <a" in content


def test_people_who_are_not_active_staff_get_no_buttons(django_user_model):
    listing = make_listing_in(PublicationState.IN_REVIEW)
    seeker = django_user_model.objects.create_user(username="seeker-3")
    retired = make_staff(REVIEWER, is_active=False)

    assert buttons(listing, seeker) == []
    assert buttons(listing, retired) == []


class TestAuditLogPage:
    def test_ops_admins_read_who_saw_what_but_nobody_edits_it(self):
        lister = make_lister(phone=PHONE)
        field = make_staff(FIELD_TEAM)
        page(client_for(field), Lister, lister.pk, reveal="phone")  # a logged "Show"
        log = AuditLog.objects.get(action="pii.view")
        ops = client_for(make_staff(OPS_ADMIN))
        url = reverse("admin:core_auditlog_changelist")

        content = ops.get(url + "?action=pii.view").content.decode()
        assert field.username in content
        assert "fields: [&#x27;phone&#x27;]" in content
        assert PHONE not in content
        change = reverse("admin:core_auditlog_change", args=[log.pk])
        assert ops.post(change, {"action": "edited"}).status_code == 403
        assert ops.get(reverse("admin:core_auditlog_add")).status_code == 403

    def test_other_roles_cannot_read_it(self):
        url = reverse("admin:core_auditlog_changelist")

        for role in (FIELD_TEAM, REVIEWER):
            assert client_for(make_staff(role)).get(url).status_code == 403
