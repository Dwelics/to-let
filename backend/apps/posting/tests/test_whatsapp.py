"""The owner's answer about a shared home through the real, signed WhatsApp webhook (ADR-0011
D-62): "YES <code>" from the owner's own number, or a button on our question. TEST DATA ONLY."""

from __future__ import annotations

import pytest
from django.utils import timezone

from apps.listings.models import Listing, PublicationState, StateReason
from apps.outbox import messages
from apps.outbox.models import InboundMessage, MessageStatus, OutboxMessage
from apps.outbox.senders import MemorySender
from apps.outbox.tests.test_owner_answers import SECRET, TOKEN, post_signed
from apps.posting.models import Contributor, Post
from apps.posting.tests.helpers import OWNER_DIGITS, sent_shared

pytestmark = pytest.mark.django_db


@pytest.fixture
def whatsapp(settings):
    settings.WHATSAPP_APP_SECRET = SECRET
    settings.WHATSAPP_VERIFY_TOKEN = TOKEN
    settings.OUTBOX_SENDER_BACKEND = "apps.outbox.senders.MemorySender"
    MemorySender.sent = []
    MemorySender.fail_with = None
    return settings


def delivered(message: dict) -> dict:
    """What Meta posts to the webhook for one message."""
    message = {"timestamp": str(int(timezone.now().timestamp())), **message}
    return {"entry": [{"changes": [{"value": {"messages": [message]}}]}]}


def written(words: str, *, sender: str = OWNER_DIGITS, message_id: str = "wamid.in-1") -> dict:
    return delivered({"id": message_id, "type": "text", "from": sender, "text": {"body": words}})


def tapped(answers: str, payload: str, *, words: str = "x", message_id: str = "wamid.in-2"):
    return delivered(
        {
            "id": message_id,
            "type": "button",
            "from": OWNER_DIGITS,
            "context": {"id": answers},
            "button": {"payload": payload, "text": words},
        }
    )


def our_question(post: Post) -> OutboxMessage:
    """Our question to the owner, as if WhatsApp had delivered it."""
    question = OutboxMessage.objects.get(listing=post.listing, template=messages.OWNER_SHARED)
    question.status = MessageStatus.SENT
    question.sent_at = timezone.now()
    question.provider_message_id = f"wamid.asked-{post.pk}"
    question.save()
    return question


def state(post: Post) -> str:
    return Listing.objects.get(pk=post.listing_id).publication_state


def outcome(message_id: str) -> str:
    return InboundMessage.objects.get(provider_message_id=message_id).outcome


def test_yes_and_the_code_shows_the_home(area, whatsapp):
    post = sent_shared()

    response = post_signed(written(f"Yes {post.code}"))

    assert response.status_code == 200
    assert outcome("wamid.in-1") == "shown"
    assert state(post) == PublicationState.PUBLISHED


def test_the_code_from_another_number_is_refused(area, whatsapp):
    post = sent_shared()

    post_signed(written(f"YES {post.code}", sender="919000000001"))

    assert outcome("wamid.in-1") == "wrong_number"
    assert state(post) == PublicationState.DRAFT


def test_yes_on_our_question_shows_the_home_and_thanks_the_owner(area, whatsapp):
    post = sent_shared()
    question = our_question(post)

    post_signed(tapped(question.provider_message_id, messages.SHOW_IT))

    assert outcome("wamid.in-2") == "shown"
    assert state(post) == PublicationState.PUBLISHED
    thanks = OutboxMessage.objects.get(template=messages.OWNER_SHARED_THANKS)
    assert thanks.lister == question.lister


def test_not_my_home_on_our_question_closes_it_with_a_strike(area, whatsapp):
    post = sent_shared()
    question = our_question(post)

    post_signed(tapped(question.provider_message_id, messages.NOT_MINE))
    post_signed(tapped(question.provider_message_id, messages.NOT_MINE))  # Meta sends it again

    assert outcome("wamid.in-2") == "closed"
    listing = Listing.objects.get(pk=post.listing_id)
    assert listing.state_reason == StateReason.NOT_OWNER_CLAIM
    assert Contributor.objects.get(user=post.poster).strikes == 1
    assert not OutboxMessage.objects.filter(template=messages.OWNER_SHARED_THANKS).exists()


@pytest.mark.parametrize("words", ["Not free now", "ಈಗ ಖಾಲಿ ಇಲ್ಲ"])
def test_a_button_without_our_payload_is_read_by_its_words(area, whatsapp, words):
    post = sent_shared()
    question = our_question(post)

    post_signed(tapped(question.provider_message_id, "", words=words))

    assert outcome("wamid.in-2") == "closed"
    assert Listing.objects.get(pk=post.listing_id).state_reason == StateReason.NOT_AVAILABLE
