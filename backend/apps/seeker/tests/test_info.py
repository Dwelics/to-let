"""The pages trust needs and a seeker's own account (P4-I12)."""

from __future__ import annotations

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.listings.models import PublicationState
from apps.listings.tests.factories import make_listing_in
from apps.ops.tests.factories import make_staff
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = pytest.mark.django_db

PHONE = "+919876543210"


def text(response) -> str:
    return response.content.decode()


def signed_in(user: User, **options) -> Client:
    client = Client(**options)
    client.force_login(user)
    return client


@pytest.mark.parametrize(
    ("path", "english", "kannada"),
    [
        ("/privacy/", "How we use your data", "ನಿಮ್ಮ ಮಾಹಿತಿಯನ್ನು ನಾವು ಹೇಗೆ ಬಳಸುತ್ತೇವೆ"),
        ("/terms/", "Terms and rules for homes", "ನಿಯಮಗಳು ಮತ್ತು ಮನೆ ಹಾಕುವ ನಿಯಮಗಳು"),
        ("/safety/", "Stay safe", "ಸುರಕ್ಷಿತವಾಗಿರಿ"),
        ("/grievance/", "Complaints officer", "ದೂರು ಅಧಿಕಾರಿ"),
        ("/help/", "Help and questions", "ಸಹಾಯ ಮತ್ತು ಪ್ರಶ್ನೆಗಳು"),
    ],
)
def test_every_trust_page_opens_in_both_languages(path, english, kannada):
    english_page = Client().get(path)

    assert english_page.status_code == 200
    assert english in text(english_page)
    assert kannada in text(Client().get(f"{path}?lang=kn"))
    assert "<script" not in text(english_page)


def test_the_privacy_notice_says_its_version_and_whether_it_is_final(settings):
    settings.PRIVACY_NOTICE_VERSION = "dev-draft-0"
    draft = text(Client().get("/privacy/"))
    settings.PRIVACY_NOTICE_VERSION = "2027-01-v1"
    final = text(Client().get("/privacy/"))

    assert "Version dev-draft-0" in draft
    assert "not final until our lawyer checks it" in draft
    assert "Version 2027-01-v1" in final
    assert "not final" not in final


def test_the_complaints_officer_is_named_once_appointed(settings):
    settings.GRIEVANCE_OFFICER_NAME = ""
    assert "We are appointing our complaints officer" in text(Client().get("/grievance/"))

    settings.GRIEVANCE_OFFICER_NAME = "A. Officer"
    settings.GRIEVANCE_OFFICER_EMAIL = "grievance@example.in"
    page = text(Client().get("/grievance/"))
    assert "Name: A. Officer" in page
    assert "grievance@example.in" in page
    assert "appointing" not in page


def test_every_seeker_page_links_the_trust_pages_from_help():
    page = text(Client().get("/find/"))

    for path in ("/privacy/", "/terms/", "/safety/", "/grievance/", "/help/", "/me/"):
        assert f'href="{path}"' in page


def test_the_code_page_links_the_privacy_notice():
    listing = make_listing_in(PublicationState.PUBLISHED)
    ConsentRecord.objects.create(
        lister=listing.lister,
        listing=listing,
        purpose=ConsentPurpose.CONTACT_CALL,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="test-v1",
    )

    page = Client().post(
        f"/homes/{listing.public_id}/contact/", {"phone": "9876543210"}, follow=True
    )

    assert 'href="/privacy/"' in text(page)


# --- My account ---------------------------------------------------------------------------------


def test_my_account_signed_out_says_how_to_sign_in():
    page = text(Client().get("/me/"))

    assert "You are not signed in" in page
    assert 'action="/me/sign-out/"' not in page


def test_my_account_shows_only_the_masked_number_and_the_ways_out():
    seeker = User.objects.create_user(username="s-1", phone=PHONE)

    page = text(signed_in(seeker).get("/me/"))

    assert "3210" in page
    assert "9876543210" not in page
    assert 'action="/me/sign-out/"' in page
    assert 'href="/me/delete/"' in page


def test_sign_out_ends_the_seekers_session():
    seeker = User.objects.create_user(username="s-2", phone=PHONE)
    client = signed_in(seeker)

    response = client.post("/me/sign-out/")

    assert response["Location"] == "/me/?out=1"
    assert "_auth_user_id" not in client.session
    assert "You are signed out" in text(client.get("/me/?out=1"))


def test_delete_my_account_erases_the_number_and_signs_out():
    seeker = User.objects.create_user(username="s-3", phone=PHONE)
    client = signed_in(seeker)

    assert "Delete your account?" in text(client.get("/me/delete/"))
    response = client.post("/me/delete/")

    assert response["Location"] == "/me/?deleted=1"
    seeker.refresh_from_db()
    assert seeker.phone in (None, "")
    assert "_auth_user_id" not in client.session


def test_staff_accounts_are_never_deleted_here():
    staff = make_staff()

    assert signed_in(staff).post("/me/delete/").status_code == 404
    assert User.objects.filter(pk=staff.pk, is_active=True).exists()


@pytest.mark.parametrize("path", ["/me/sign-out/", "/me/delete/"])
def test_sign_out_and_delete_need_the_forms_safety_token(path):
    seeker = User.objects.create_user(username="s-4", phone=PHONE)
    client = signed_in(seeker, enforce_csrf_checks=True)

    response = client.post(path)

    assert response.status_code == 403
    seeker.refresh_from_db()
    assert seeker.phone == PHONE
