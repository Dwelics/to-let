"""The owner's answer about a shared home through the real, signed WhatsApp webhook (ADR-0011
D-62): "YES <code>" from the owner's own number, or a button on our question. TEST DATA ONLY."""

from __future__ import annotations

import pytest
from django.utils import timezone

from apps.listings import lifecycle
from apps.listings.models import Listing, PublicationState, StateReason
from apps.ops.roles import REVIEWER
from apps.ops.tests.factories import make_staff
from apps.outbox import messages
from apps.outbox.models import InboundMessage, MessageStatus, OutboxMessage
from apps.outbox.senders import MemorySender
from apps.outbox.tests.test_owner_answers import SECRET, TOKEN, post_signed
from apps.posting.models import Contributor, Post, Standing
from apps.posting.tests.helpers import OWNER_DIGITS, person, sent_shared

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


def replies() -> list[str]:
    """Our answers to the owner's yes."""
    answers = (messages.OWNER_SHARED_THANKS, messages.OWNER_SHARED_CHECKING)
    ours = OutboxMessage.objects.filter(template__in=answers)
    return list(ours.values_list("template", flat=True))


def checked_poster():
    """A poster with 2 strikes: the checks send each of their homes to a person first."""
    poster = person()
    Contributor.objects.create(
        user=poster, phone_hash=poster.phone_hash, strikes=2, standing=Standing.CHECKED
    )
    return poster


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
    assert replies() == []  # nobody is thanked: the owner never said yes


def test_yes_on_our_question_shows_the_home_and_thanks_the_owner(area, whatsapp):
    post = sent_shared()
    question = our_question(post)

    post_signed(tapped(question.provider_message_id, messages.SHOW_IT))

    assert outcome("wamid.in-2") == "shown"
    assert state(post) == PublicationState.PUBLISHED
    thanks = OutboxMessage.objects.get(template=messages.OWNER_SHARED_THANKS)
    assert thanks.lister == question.lister


def test_a_typed_yes_thanks_the_owner_as_a_tap_does(area, whatsapp):
    post = sent_shared()
    question = our_question(post)

    post_signed(written(f"YES {post.code}"))

    assert replies() == [messages.OWNER_SHARED_THANKS]
    thanks = OutboxMessage.objects.get(template=messages.OWNER_SHARED_THANKS)
    assert thanks.lister == question.lister
    assert InboundMessage.objects.get(provider_message_id="wamid.in-1").reply_to == question


@pytest.mark.parametrize("how", ["tap", "typed"])
def test_a_home_a_person_checks_first_is_never_called_shown(area, whatsapp, how):
    post = sent_shared(user=checked_poster())
    question = our_question(post)

    if how == "tap":
        post_signed(tapped(question.provider_message_id, messages.SHOW_IT))
    else:
        post_signed(written(f"YES {post.code}"))

    assert state(post) == PublicationState.SUBMITTED
    assert replies() == [messages.OWNER_SHARED_CHECKING]


def test_the_owner_hears_when_a_home_checked_first_is_shown(area, whatsapp):
    post = sent_shared(user=checked_poster())
    question = our_question(post)
    post_signed(tapped(question.provider_message_id, messages.SHOW_IT))
    reviewer = make_staff(REVIEWER)
    listing = Listing.objects.get(pk=post.listing_id)

    lifecycle.start_review(listing, by=reviewer)
    lifecycle.approve(listing, by=reviewer, note="Looked at it")

    live = OutboxMessage.objects.get(template=messages.OWNER_SHARED_LIVE)
    assert live.lister == question.lister
    assert live.params["bhk"] == "2 BHK"
    assert live.params["area"] == listing.home.locality.name
    assert replies() == [messages.OWNER_SHARED_CHECKING]


def test_a_home_shown_at_once_gets_no_second_message(area, whatsapp):
    post = sent_shared()
    question = our_question(post)

    post_signed(tapped(question.provider_message_id, messages.SHOW_IT))

    assert replies() == [messages.OWNER_SHARED_THANKS]
    assert not OutboxMessage.objects.filter(template=messages.OWNER_SHARED_LIVE).exists()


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
