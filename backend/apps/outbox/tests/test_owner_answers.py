"""The owner's weekly "still free?" (P4-I06), the WhatsApp webhook, and seekers' alerts (P4-I07)."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.listings.models import Listing, PublicationState, Source
from apps.listings.owner_check import queue_owner_checks
from apps.listings.tests.factories import make_listing_in
from apps.outbox import messages
from apps.outbox.models import AlertedHome, InboundMessage, MessageStatus, OutboxMessage
from apps.outbox.senders import MemorySender
from apps.outbox.service import INDIA
from apps.outbox.service import send_due as send_now
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = pytest.mark.django_db

SECRET, TOKEN = "an-app-secret-for-tests", "a-verify-token-for-tests"


def send_due():
    """The outbox's run at 10 am in India tomorrow: never in the quiet hours (9 pm to 8 am),
    whatever the clock says when the tests run, and after every message queued here."""
    daytime = (timezone.now() + timedelta(days=1)).astimezone(INDIA).replace(hour=10, minute=0)
    return send_now(now=daytime)


@pytest.fixture
def whatsapp(settings):
    settings.WHATSAPP_APP_SECRET = SECRET
    settings.WHATSAPP_VERIFY_TOKEN = TOKEN
    settings.OUTBOX_SENDER_BACKEND = "apps.outbox.senders.MemorySender"
    MemorySender.sent = []
    MemorySender.fail_with = None
    return settings


def said_yes(listing: Listing, purpose=ConsentPurpose.OWNER_UPDATES) -> None:
    ConsentRecord.objects.create(
        lister=listing.lister,
        listing=listing,
        purpose=purpose,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="test-v1",
    )


def answered_days_ago(days: float, **fields) -> Listing:
    listing = make_listing_in(PublicationState.PUBLISHED, **fields)
    Listing.objects.filter(pk=listing.pk).update(
        last_confirmed_at=timezone.now() - timedelta(days=days)
    )
    listing.refresh_from_db()
    return listing


def post_signed(payload: dict):
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return Client().post(
        "/hooks/whatsapp/",
        body,
        content_type="application/json",
        HTTP_X_HUB_SIGNATURE_256=signature,
    )


def a_tap(message_id: str, answers: str, payload: str) -> dict:
    return {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": message_id,
                                    "type": "button",
                                    "from": "919876543210",
                                    "timestamp": str(int(timezone.now().timestamp())),
                                    "context": {"id": answers},
                                    "button": {"payload": payload, "text": "x"},
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }


# --- The weekly question -------------------------------------------------------------------------


def test_a_home_answered_five_days_ago_is_asked_once_with_the_owners_yes(whatsapp):
    asked = answered_days_ago(5.5)
    fresh = answered_days_ago(1)
    said_yes(asked)
    said_yes(fresh)

    first = queue_owner_checks()
    again = queue_owner_checks()

    assert first["asked"] == 1
    assert again == {"asked": 0, "reminded": 0, "expired": 0}
    message = OutboxMessage.objects.get(listing=asked)
    assert message.template == messages.OWNER_CHECK
    assert message.consent_purpose == ConsentPurpose.OWNER_UPDATES
    assert not OutboxMessage.objects.filter(listing=fresh).exists()


def test_without_the_owners_yes_nothing_is_sent(whatsapp):
    answered_days_ago(5.5)
    queue_owner_checks()

    send_due()

    assert MemorySender.sent == []
    assert OutboxMessage.objects.get().status == MessageStatus.CANCELLED


def test_demo_homes_never_get_a_message(whatsapp):
    sample = answered_days_ago(5.5, source=Source.DEMO)
    said_yes(sample)

    queue_owner_checks()

    assert not OutboxMessage.objects.exists()


# --- The webhook ---------------------------------------------------------------------------------


def test_metas_check_answers_the_challenge_with_the_right_token(whatsapp):
    ok = Client().get(
        "/hooks/whatsapp/",
        {"hub.mode": "subscribe", "hub.verify_token": TOKEN, "hub.challenge": "42"},
    )
    wrong = Client().get(
        "/hooks/whatsapp/",
        {"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"},
    )

    assert (ok.status_code, ok.content) == (200, b"42")
    assert wrong.status_code == 403


def test_an_unsigned_or_badly_signed_post_is_refused(whatsapp):
    body = json.dumps(a_tap("wamid.x", "wamid.y", "still_free")).encode()

    unsigned = Client().post("/hooks/whatsapp/", body, content_type="application/json")
    forged = Client().post(
        "/hooks/whatsapp/",
        body,
        content_type="application/json",
        HTTP_X_HUB_SIGNATURE_256="sha256=00",
    )

    assert unsigned.status_code == 403
    assert forged.status_code == 403
    assert not InboundMessage.objects.exists()


def test_still_free_confirms_the_home_once_even_if_meta_sends_it_twice(whatsapp):
    listing = answered_days_ago(5.5)
    said_yes(listing)
    queue_owner_checks()
    send_due()
    ours = OutboxMessage.objects.get(listing=listing)

    first = post_signed(a_tap("wamid.tap1", ours.provider_message_id, "still_free"))
    second = post_signed(a_tap("wamid.tap1", ours.provider_message_id, "still_free"))

    listing.refresh_from_db()
    assert first.status_code == second.status_code == 200
    assert listing.last_confirmed_at > timezone.now() - timedelta(minutes=5)
    assert listing.last_confirmed_source == "owner_whatsapp"
    assert InboundMessage.objects.get().outcome == "confirmed"
    assert OutboxMessage.objects.filter(template=messages.OWNER_THANKS).count() == 1


def test_rented_closes_the_home(whatsapp):
    listing = answered_days_ago(5.5)
    said_yes(listing)
    queue_owner_checks()
    send_due()
    ours = OutboxMessage.objects.get(listing=listing)

    post_signed(a_tap("wamid.tap2", ours.provider_message_id, "rented"))

    listing.refresh_from_db()
    assert listing.availability_state == "rented"
    assert not Listing.objects.for_seekers().filter(pk=listing.pk).exists()


def test_stop_withdraws_the_owners_yes(whatsapp):
    listing = answered_days_ago(5.5)
    said_yes(listing)
    queue_owner_checks()
    send_due()
    ours = OutboxMessage.objects.get(listing=listing)
    stop = a_tap("wamid.stop", ours.provider_message_id, "")
    stop["entry"][0]["changes"][0]["value"]["messages"][0].update(
        {"type": "text", "text": {"body": "STOP"}}
    )

    post_signed(stop)

    assert (
        not ConsentRecord.objects.active()
        .filter(lister=listing.lister, purpose=ConsentPurpose.OWNER_UPDATES)
        .exists()
    )


def test_a_bad_message_still_gets_200_so_meta_does_not_resend_it(whatsapp):
    response = post_signed(
        {"entry": [{"changes": [{"value": {"messages": [{"id": "wamid.odd"}]}}]}]}
    )

    assert response.status_code == 200
    assert InboundMessage.objects.get().outcome == "ignored"


# --- Seekers' alerts (P4-I07) --------------------------------------------------------------------


def a_seeker_wishing(query: str = "type=rent"):
    from apps.accounts.models import User
    from apps.seeker.contact import save_wish

    user = User.objects.create_user(username="wisher", phone="9876500001")
    save_wish(user, query)
    return user


def test_a_home_shown_after_the_wish_brings_one_message_a_day(whatsapp):
    from apps.seeker.alerts import queue_alerts

    user = a_seeker_wishing()
    first = make_listing_in(PublicationState.PUBLISHED, rent_amount=15000)
    second = make_listing_in(PublicationState.PUBLISHED, rent_amount=16000)

    assert queue_alerts() == 1
    assert queue_alerts() == 0  # today's message is queued already
    message = OutboxMessage.objects.get(user=user, template=messages.SEEKER_ALERT)
    assert message.params["count"] == 2
    assert message.params["link"].endswith("/?type=rent")
    assert set(AlertedHome.objects.filter(user=user).values_list("listing_id", flat=True)) == {
        first.pk,
        second.pk,
    }


def test_no_alert_without_the_seekers_yes_or_for_a_home_no_longer_shown(whatsapp):
    from apps.seeker.alerts import queue_alerts

    user = a_seeker_wishing()
    listing = make_listing_in(PublicationState.PUBLISHED, rent_amount=15000)
    queue_alerts()
    Listing.objects.filter(pk=listing.pk).update(publication_state=PublicationState.EXPIRED)

    send_due()

    message = OutboxMessage.objects.get(user=user)
    assert message.status == MessageStatus.CANCELLED  # none of its homes is shown now
    assert MemorySender.sent == []
    ConsentRecord.objects.filter(user=user).update(withdrawn_at=timezone.now())
    make_listing_in(PublicationState.PUBLISHED, rent_amount=17000)
    assert queue_alerts() == 0
