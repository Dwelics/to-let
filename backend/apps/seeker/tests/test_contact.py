"""The phone code -> the owner's number (P4-I04, F2-06…F2-09, ADR-0009 §2.10). TEST DATA ONLY."""

from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import unquote

import pytest
from django.contrib.sessions.models import Session
from django.test import Client
from django.utils import timezone

from apps.accounts.models import OtpChallenge, User
from apps.accounts.otp import MemoryOtpSender
from apps.core.models import AuditLog
from apps.listings.models import Listing, PublicationState
from apps.listings.tests.factories import make_lister, make_listing_in
from apps.ops.roles import FIELD_TEAM
from apps.ops.tests.factories import make_staff
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord
from apps.seeker.models import ContactReveal

pytestmark = pytest.mark.django_db

SEEKER_PHONE = "9811122233"
OWNER_PHONE = "9876501234"
CALL, WHATSAPP = ConsentPurpose.CONTACT_CALL, ConsentPurpose.CONTACT_WHATSAPP


def home(*purposes: str, phone: str | None = None, **fields) -> Listing:
    """A home seekers may see whose owner said yes to `purposes`."""
    lister = make_lister(display_name="Ramesh", phone=phone or OWNER_PHONE)
    listing = make_listing_in(
        PublicationState.PUBLISHED, lister=lister, rent_amount=22000, **fields
    )
    for purpose in purposes:
        ConsentRecord.objects.create(
            lister=lister,
            listing=listing,
            purpose=purpose,
            method=ConsentMethod.VERBAL_PHONE,
            notice_version="test-v1",
        )
    return listing


def text(response) -> str:
    return response.content.decode()


def policy(response) -> dict[str, list[str]]:
    header = response["Content-Security-Policy"]
    return {part.split()[0]: part.split()[1:] for part in header.split(";") if part.strip()}


def sign_in(client: Client, listing: Listing, phone: str = SEEKER_PHONE, via: str = "call"):
    """The real two steps: the number, then the code from the (in-memory) SMS."""
    base = f"/homes/{listing.public_id}/contact/"
    sent = client.post(f"{base}?via={via}", {"phone": phone})
    assert sent.status_code == 303, text(sent)
    code = MemoryOtpSender.outbox[-1].code
    notice = re.search(r'name="notice" value="([^"]*)"', text(client.get(sent["Location"])))
    return client.post(sent["Location"], {"code": code, "notice": notice.group(1)})


# --- F2-06: the number is never on a page before a right code ---------------------------------


def test_without_the_code_the_page_asks_your_number_and_never_shows_the_owners():
    listing = home(CALL, WHATSAPP)

    response = Client().get(f"/homes/{listing.public_id}/contact/?via=call")

    body = text(response)
    assert response.status_code == 200
    assert "Your mobile number" in body
    assert "We send you a code to check it&#x27;s you." in body
    assert "Step 1 of 2" in body
    assert OWNER_PHONE not in body
    assert "98765 01234" not in body
    assert "Ramesh" not in body
    assert 'inputmode="tel"' in body
    assert "no-store" in response["Cache-Control"]
    rules = policy(response)
    assert rules["form-action"] == ["'self'"]
    assert "script-src" not in rules  # only the code page runs a script


def test_the_home_page_buttons_open_the_phone_code():
    listing = home(CALL, WHATSAPP)

    body = text(Client().get(f"/homes/{listing.public_id}/"))

    assert f'href="/homes/{listing.public_id}/contact/?via=call"' in body
    assert f'href="/homes/{listing.public_id}/contact/?via=whatsapp"' in body


def test_a_wrong_looking_number_says_so_and_sends_nothing():
    listing = home(CALL)

    response = Client().post(f"/homes/{listing.public_id}/contact/?via=call", {"phone": "12345"})

    assert "That doesn&#x27;t look like a mobile number." in text(response)
    assert not MemoryOtpSender.outbox


def test_the_typed_number_waits_in_the_session_encrypted():
    listing = home(CALL)
    client = Client()

    client.post(f"/homes/{listing.public_id}/contact/?via=call", {"phone": SEEKER_PHONE})

    stored = Session.objects.get().session_data
    assert SEEKER_PHONE not in stored
    assert SEEKER_PHONE not in str(Session.objects.get().get_decoded())


# --- F2-07 / F2-09: the code -------------------------------------------------------------------


def test_the_code_page_says_where_the_code_went_and_lets_android_fill_it():
    listing = home(CALL)
    client = Client()
    sent = client.post(f"/homes/{listing.public_id}/contact/?via=call", {"phone": SEEKER_PHONE})

    response = client.get(sent["Location"])

    body = text(response)
    assert "We sent a 6-digit code (OTP) by SMS to 98111 22233." in body
    assert 'autocomplete="one-time-code"' in body
    assert 'inputmode="numeric"' in body
    assert "Step 2 of 2" in body
    assert "Send again in 60 s" in body or "Send again in 59 s" in body
    assert policy(response)["script-src"] == ["'self'"]  # our own file, nothing inline
    assert "<script>" not in body
    assert "unsafe-inline" not in response["Content-Security-Policy"]
    assert "no-store" in response["Cache-Control"]


def test_a_wrong_code_says_what_happened_and_how_many_tries_are_left():
    listing = home(CALL)
    client = Client()
    sent = client.post(f"/homes/{listing.public_id}/contact/?via=call", {"phone": SEEKER_PHONE})
    right = MemoryOtpSender.outbox[-1].code
    wrong = "000000" if right != "000000" else "111111"

    response = client.post(sent["Location"], {"code": wrong, "notice": "dev-draft-0"})

    body = text(response)
    assert "That code is not right. Check the SMS and type it again." in body
    assert "4 tries left" in body
    assert 'data-screen="F2-09"' in body
    assert OWNER_PHONE not in body
    assert "_auth_user_id" not in client.session


def test_a_right_code_signs_in_and_opens_the_owners_number_with_the_safety_line():
    listing = home(CALL, WHATSAPP)
    client = Client()

    after = sign_in(client, listing)

    assert after.status_code == 303
    assert after["Location"] == f"/homes/{listing.public_id}/contact/?via=call"
    response = client.get(after["Location"])
    body = text(response)
    assert response.status_code == 200
    assert "Owner&#x27;s number" in body
    assert "98765 01234" in body
    assert "Ramesh · Owner" in body
    assert "Never pay any money before you see the home and meet the owner." in body
    assert "When you call, the owner will see your number, like any call." in body
    assert "You can see 9 more numbers today." in body
    assert 'href="tel:+919876501234"' in body
    wa = re.search(r'href="(https://wa\.me/919876501234\?text=[^"]+)"', body).group(1)
    assert "Hello, I saw your 1 BHK home on To-Let" in unquote(wa.replace("&amp;", "&"))
    assert "no-store" in response["Cache-Control"]
    # Signed in as a seeker; the privacy notice they agreed to is recorded.
    user = User.objects.get(phone_hash=User.hash_for(SEEKER_PHONE))
    assert client.session["_auth_user_id"] == str(user.pk)
    assert user.consents.filter(purpose=ConsentPurpose.PRIVACY_NOTICE).exists()


def test_every_reveal_is_written_down_once_a_day_and_audited():
    listing = home(CALL)
    client = Client()
    sign_in(client, listing)

    for _ in range(3):  # reloads and the back button
        client.get(f"/homes/{listing.public_id}/contact/?via=call")

    reveal = ContactReveal.objects.get()
    assert (reveal.listing, reveal.channel, reveal.day) == (
        listing,
        "call",
        timezone.localdate(),
    )
    audits = AuditLog.objects.filter(action="contact.reveal")
    assert audits.count() == 1
    assert audits.get().changes == {"via": "call"}
    assert OWNER_PHONE not in str(audits.get().changes)


def test_the_daily_limit_counts_homes_not_reloads(settings):
    settings.SEEKER_NUMBERS_PER_DAY = 2
    first, second, third = (
        home(CALL),
        home(CALL, phone="9876509999"),
        home(CALL, phone="9876508888"),
    )
    client = Client()
    sign_in(client, first)
    assert "You can see 1 more numbers today." in text(
        client.get(f"/homes/{first.public_id}/contact/")
    )

    last = client.get(f"/homes/{second.public_id}/contact/")
    blocked = client.get(f"/homes/{third.public_id}/contact/")
    again = client.get(f"/homes/{first.public_id}/contact/")

    assert "This was your last number for today." in text(last)
    assert blocked.status_code == 429
    assert "That&#x27;s all for today" in text(blocked)
    assert "98765 08888" not in text(blocked)
    assert again.status_code == 200
    assert "98765 01234" in text(again)
    assert ContactReveal.objects.count() == 2


def test_yesterdays_numbers_do_not_count_today(settings):
    settings.SEEKER_NUMBERS_PER_DAY = 1
    first, second = home(CALL), home(CALL, phone="9876509999")
    client = Client()
    sign_in(client, first)
    ContactReveal.objects.update(day=timezone.localdate() - timedelta(days=1))

    assert client.get(f"/homes/{second.public_id}/contact/").status_code == 200


# --- Only what the owner allowed -----------------------------------------------------------------


def test_only_the_channels_the_owner_allowed():
    call_only, chat_only, neither = (
        home(CALL),
        home(WHATSAPP, phone="9876509999"),
        home(phone="9876508888"),
    )
    client = Client()
    sign_in(client, call_only)

    call_page = text(client.get(f"/homes/{call_only.public_id}/contact/"))
    chat_page = text(client.get(f"/homes/{chat_only.public_id}/contact/?via=whatsapp"))
    no_number = client.get(f"/homes/{neither.public_id}/contact/")

    assert "tel:" in call_page
    assert "wa.me" not in call_page
    assert "wa.me" in chat_page
    assert "tel:" not in chat_page
    assert re.search(
        r'<a class="btn btn-primary" href="https://wa\.me/[^"]+"[^>]*data-main', chat_page
    )
    assert no_number.status_code == 303
    assert no_number["Location"] == f"/homes/{neither.public_id}/#help"
    assert "98765 08888" not in text(no_number)


def test_a_withdrawn_yes_hides_the_number_again():
    listing = home(CALL)
    client = Client()
    sign_in(client, listing)
    ConsentRecord.objects.filter(listing=listing).update(withdrawn_at=timezone.now())

    response = client.get(f"/homes/{listing.public_id}/contact/")

    assert response.status_code == 303
    assert OWNER_PHONE[-5:] not in text(response)


def test_a_hidden_home_answers_like_a_made_up_address():
    listing = home(CALL)
    client = Client()
    sign_in(client, listing)
    Listing.objects.filter(pk=listing.pk).update(
        last_confirmed_at=timezone.now() - timedelta(days=8)
    )

    old = client.get(f"/homes/{listing.public_id}/contact/")
    made_up = client.get("/homes/abc123def456/contact/")

    assert old.status_code == made_up.status_code == 404
    assert "98765 01234" not in text(old)


def test_a_broker_and_a_caretaker_are_named_as_such():
    broker = home(CALL, lister_role="broker", brokerage_amount=15000)
    caretaker = home(CALL, phone="9876509999", lister_role="caretaker")
    client = Client()
    sign_in(client, broker)

    assert "Broker&#x27;s number" in text(client.get(f"/homes/{broker.public_id}/contact/"))
    assert "Caretaker&#x27;s number" in text(client.get(f"/homes/{caretaker.public_id}/contact/"))


# --- Who is a seeker ------------------------------------------------------------------------------


def test_a_staff_session_gets_the_phone_step_not_the_number():
    listing = home(CALL)
    client = Client()
    client.force_login(make_staff(FIELD_TEAM))

    body = text(client.get(f"/homes/{listing.public_id}/contact/"))

    assert "Your mobile number" in body
    assert "98765 01234" not in body
    assert not ContactReveal.objects.exists()


def test_a_staff_members_phone_cannot_sign_in_here():
    listing = home(CALL)
    make_staff(FIELD_TEAM, phone=SEEKER_PHONE)
    client = Client()

    response = sign_in(client, listing)

    assert "Team accounts can&#x27;t be used here." in text(response)
    assert "_auth_user_id" not in client.session


# --- Limits and forgery --------------------------------------------------------------------------


def test_the_forms_need_the_csrf_token():
    listing = home(CALL)
    client = Client(enforce_csrf_checks=True)

    response = client.post(f"/homes/{listing.public_id}/contact/", {"phone": SEEKER_PHONE})

    assert response.status_code == 403
    assert not MemoryOtpSender.outbox


def test_one_address_shares_the_apis_limit_for_asking_codes(settings):
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {
            **settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
            "otp_request": "1/hour",
        },
    }
    listing = home(CALL)
    client = Client()
    client.post(f"/homes/{listing.public_id}/contact/", {"phone": SEEKER_PHONE})

    response = client.post(f"/homes/{listing.public_id}/contact/", {"phone": "9811122299"})

    assert response.status_code == 429
    assert "Too many tries." in text(response)
    assert len(MemoryOtpSender.outbox) == 1


def test_going_back_with_the_same_number_keeps_the_code_already_sent():
    listing = home(CALL)
    client = Client()
    url = f"/homes/{listing.public_id}/contact/?via=call"
    client.post(url, {"phone": SEEKER_PHONE})

    again = client.post(url, {"phone": f"+91 {SEEKER_PHONE}"})

    assert again.status_code == 303
    assert "/contact/code/" in again["Location"]
    assert len(MemoryOtpSender.outbox) == 1  # no second SMS within the minute


def test_send_the_code_again_after_the_minute():
    listing = home(CALL)
    client = Client()
    sent = client.post(f"/homes/{listing.public_id}/contact/", {"phone": SEEKER_PHONE})
    OtpChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=2))

    response = client.post(sent["Location"], {"action": "resend"})

    assert response.status_code == 303
    assert len(MemoryOtpSender.outbox) == 2


def test_the_code_page_without_a_number_goes_back_to_the_first_step():
    listing = home(CALL)

    response = Client().get(f"/homes/{listing.public_id}/contact/code/?via=call")

    assert response.status_code == 303
    assert response["Location"].startswith(f"/homes/{listing.public_id}/contact/?via=call")


def test_robots_keep_out_of_the_phone_steps():
    body = text(Client().get("/robots.txt"))

    assert "Disallow: /homes/*/contact/" in body
    assert "Disallow: /tell-me/" in body
    assert "Disallow: /my-searches/" in body
