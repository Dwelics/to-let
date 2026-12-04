"""Demo mode (ADR-0010 D-55): the "Try To-Let" page, one-tap sign-in, the code on screen,
demo homes shown only in demo mode."""

from __future__ import annotations

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.core.models import AuditLog
from apps.demo.otp import DemoOtpSender, waiting_code
from apps.demo.staff import ROLES, demo_staff
from apps.listings.models import Listing, PublicationState, Source
from apps.listings.tests.factories import make_listing_in
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN, REVIEWER
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = pytest.mark.django_db

DEMO_SENDER = "apps.demo.otp.DemoOtpSender"


def callable_home(**fields) -> Listing:
    """A shown home whose owner said yes to calls (so the phone code is asked)."""
    listing = make_listing_in(PublicationState.PUBLISHED, **fields)
    ConsentRecord.objects.create(
        lister=listing.lister,
        listing=listing,
        purpose=ConsentPurpose.CONTACT_CALL,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="test-v1",
    )
    return listing


@pytest.fixture
def demo_on(settings):
    settings.DEMO_MODE = True
    settings.DEMO_KEY = ""
    return settings


# --- Demo homes are shown only in demo mode -------------------------------------------------------


def test_demo_homes_are_hidden_unless_demo_mode_is_on(settings):
    real = make_listing_in(PublicationState.PUBLISHED)
    sample = make_listing_in(PublicationState.PUBLISHED, source=Source.DEMO)

    settings.DEMO_MODE = False
    assert set(Listing.objects.for_seekers()) == {real}
    assert Client().get(f"/homes/{sample.public_id}/").status_code == 404

    settings.DEMO_MODE = True
    assert set(Listing.objects.for_seekers()) == {real, sample}
    assert Client().get(f"/homes/{sample.public_id}/").status_code == 200


def test_the_ribbon_says_demo_on_every_seeker_page_only_in_demo_mode(settings):
    settings.DEMO_MODE = False
    assert "demo-ribbon" not in Client().get("/find/").content.decode()

    settings.DEMO_MODE = True
    page = Client().get("/find/").content.decode()
    assert 'class="demo-ribbon"' in page
    assert "Demo · sample homes" in page


# --- The "Try To-Let" page ------------------------------------------------------------------


def test_the_demo_page_does_not_exist_without_demo_mode(settings):
    settings.DEMO_MODE = False

    assert Client().get("/demo/").status_code == 404
    assert Client().post("/demo/sign-in/field/").status_code == 404


def test_the_demo_page_shows_everyone_with_one_tap_sign_in(demo_on):
    page = Client().get("/demo/")
    text = page.content.decode()

    assert page.status_code == 200
    assert "Try To-Let" in text
    for role in ROLES:
        assert f'action="/demo/sign-in/{role}/"' in text
    assert 'href="/"' in text  # the seeker's card opens the homes
    assert "csrfmiddlewaretoken" in text
    assert "noindex" in text
    assert "<script" not in text


def test_the_demo_page_is_in_kannada_too(demo_on):
    text = Client().get("/demo/?lang=kn").content.decode()

    assert "To-Let ಬಳಸಿ ನೋಡಿ" in text


@pytest.mark.parametrize(
    ("role", "group", "screen"),
    [
        ("field", FIELD_TEAM, "/team/"),
        ("reviewer", REVIEWER, "/review/"),
        ("office", OPS_ADMIN, None),
    ],
)
def test_one_tap_signs_in_the_demo_teammate_of_that_role(demo_on, role, group, screen):
    client = Client()

    response = client.post(f"/demo/sign-in/{role}/")

    assert response.status_code == 302
    assert response["Location"] == (screen or "/" + demo_on.ADMIN_URL)
    user = User.objects.get(username=ROLES[role].username)
    assert client.session["_auth_user_id"] == str(user.pk)
    assert not user.has_usable_password()
    assert user.is_staff
    assert not user.is_superuser
    assert list(user.groups.values_list("name", flat=True)) == [group]
    assert AuditLog.objects.filter(action="demo.signin", actor=user).exists()


def test_one_tap_needs_the_forms_safety_token(demo_on):
    response = Client(enforce_csrf_checks=True).post("/demo/sign-in/field/")

    assert response.status_code == 403
    assert not User.objects.filter(username=ROLES["field"].username).exists()


def test_an_unknown_role_does_not_exist(demo_on):
    assert Client().post("/demo/sign-in/superuser/").status_code == 404


def test_signing_in_again_puts_back_a_lost_role_and_takes_a_password_away(demo_on):
    user = demo_staff("field")
    user.set_password("x" * 12)
    user.is_superuser = True
    user.save()

    again = demo_staff("field")

    assert not again.has_usable_password()
    assert not again.is_superuser
    assert list(again.groups.values_list("name", flat=True)) == [FIELD_TEAM]


def test_on_a_demo_server_the_team_screens_need_the_key_once(demo_on):
    demo_on.DEMO_KEY = "k3y-for-the-demo-server"
    client = Client()

    assert "Ask for the demo key" in client.get("/demo/").content.decode()
    assert client.post("/demo/sign-in/field/")["Location"] == "/demo/"
    assert "_auth_user_id" not in client.session

    client.get("/demo/?key=wrong-key-entirely")
    assert client.post("/demo/sign-in/field/")["Location"] == "/demo/"

    response = client.get("/demo/?key=k3y-for-the-demo-server")
    assert response["Location"] == "/demo/"  # the key leaves the address bar at once
    assert client.post("/demo/sign-in/field/")["Location"] == "/team/"
    # Changing role keeps the key's mark.
    assert client.post("/demo/sign-in/reviewer/")["Location"] == "/review/"


# --- The phone code on screen ----------------------------------------------------------------


def test_the_demo_sender_keeps_the_code_only_for_the_code_page(demo_on):
    demo_on.OTP_SENDER_BACKEND = DEMO_SENDER
    DemoOtpSender().send(phone="+919876543210", code="482913", language="en")

    assert waiting_code("+919876543210") == "482913"
    assert waiting_code("+919876543211") is None

    demo_on.DEMO_MODE = False
    assert waiting_code("+919876543210") is None
    demo_on.DEMO_MODE = True
    demo_on.OTP_SENDER_BACKEND = "apps.accounts.otp.ConsoleOtpSender"
    assert waiting_code("+919876543210") is None


def test_the_code_page_shows_the_code_in_demo_mode(demo_on):
    demo_on.OTP_SENDER_BACKEND = DEMO_SENDER
    listing = callable_home()
    client = Client()

    page = client.post(f"/homes/{listing.public_id}/contact/", {"phone": "9876543210"}, follow=True)
    text = page.content.decode()

    assert "Demo: your code is" in text
    assert waiting_code("+919876543210") in text


def test_the_team_and_review_screens_offer_the_demo_link_only_in_demo_mode(settings):
    settings.DEMO_MODE = False
    assert 'data-demo="1"' not in Client().get("/team/").content.decode()
    assert 'data-demo="1"' not in Client().get("/review/").content.decode()

    settings.DEMO_MODE = True
    assert 'data-demo="1"' in Client().get("/team/").content.decode()
    assert 'data-demo="1"' in Client().get("/review/").content.decode()


def test_a_demo_homes_number_page_says_calls_are_off_and_offers_no_call(demo_on):
    demo_on.OTP_SENDER_BACKEND = DEMO_SENDER
    listing = callable_home(source=Source.DEMO)
    client = Client()
    sent = client.post(f"/homes/{listing.public_id}/contact/", {"phone": "9876543210"})
    code = waiting_code("+919876543210")

    page = client.post(
        sent["Location"], {"code": code, "notice": demo_on.PRIVACY_NOTICE_VERSION}, follow=True
    )
    text = page.content.decode()

    assert "calls are off" in text
    assert "tel:" not in text
    assert "wa.me" not in text
