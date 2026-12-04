"""The owner's phone in demo mode (ADR-0011): our WhatsApp messages and the owner's answers,
handled by the real webhook code. TEST DATA ONLY."""

from __future__ import annotations

import re

import pytest
from django.test import Client

from apps.listings.models import Listing, PublicationState
from apps.outbox.models import MessageStatus, OutboxMessage
from apps.posting.models import Post
from apps.posting.tests.helpers import make_area, sent_shared, signed_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo_on(settings):
    settings.DEMO_MODE = True
    settings.DEMO_KEY = ""
    return settings


@pytest.fixture
def waiting():
    """A tenant shared a home; To-Let asked its owner on WhatsApp."""
    make_area()
    return sent_shared()


def text(response) -> str:
    return response.content.decode()


def chat_of(post: Post) -> str:
    return f"/demo/phone/?home={post.listing.public_id}"


def test_the_owners_phone_exists_only_in_demo_mode(settings, waiting):
    settings.DEMO_MODE = False

    assert Client().get("/demo/phone/").status_code == 404
    assert Client().get(chat_of(waiting)).status_code == 404
    assert (
        Client().post("/demo/phone/answer/", {"home": waiting.listing.public_id}).status_code == 404
    )


def test_on_a_public_demo_the_key_comes_first(demo_on, waiting):
    demo_on.DEMO_KEY = "a-demo-key"

    assert Client().get("/demo/phone/")["Location"] == "/demo/"


def test_the_list_shows_each_owner_we_wrote_to(demo_on, waiting):
    body = text(Client().get("/demo/phone/"))

    assert 'data-screen="DEMO-02"' in body
    assert f'href="{chat_of(waiting)}"' in body
    assert "Owner · 2 BHK in HSR Sector 2" in body
    assert "Someone shared your To-Let home" in body


def test_an_empty_phone_says_how_to_start(demo_on):
    assert "No messages yet." in text(Client().get("/demo/phone/"))


def test_the_chat_shows_our_question_its_buttons_and_the_code_ready_to_send(demo_on, waiting):
    body = text(Client().get(chat_of(waiting)))

    assert 'data-screen="DEMO-03"' in body
    assert waiting.code in body
    assert re.findall(r'data-answer="(\w+)"', body) == ["show_it", "not_free", "not_mine"]
    assert f'name="text" value="YES {waiting.code}"' in body
    assert "Back to the home you shared" not in body  # only for the person who shared it
    assert "Back to the home you shared" in text(signed_in(waiting.poster).get(chat_of(waiting)))


def test_a_tap_on_yes_shows_the_home(demo_on, waiting):
    client = Client()
    question = OutboxMessage.objects.get(listing=waiting.listing)

    answered = client.post(
        "/demo/phone/answer/",
        {"home": waiting.listing.public_id, "message": question.pk, "payload": "show_it"},
    )

    assert answered["Location"] == chat_of(waiting) + "#end"
    listing = Listing.objects.get(pk=waiting.listing_id)
    assert listing.publication_state == PublicationState.PUBLISHED
    question.refresh_from_db()
    assert (question.status, question.provider_message_id) == (
        MessageStatus.SENT,
        f"demo-{question.pk}",
    )
    chat = text(client.get(chat_of(waiting)))
    assert "Yes, show it" in chat
    assert "Demo: the home is on To-Let now." in chat
    assert "Thank you! Your home is on To-Let now." in chat
    # As on WhatsApp: our question, the owner's answer, then our reply to it.
    assert chat.index("Someone shared your To-Let home") < chat.index('class="msg mine"')
    assert chat.index('class="msg mine"') < chat.index("Thank you! Your home is on To-Let now.")
    assert 'name="text" value=""' in chat  # nothing waits for a yes any more


def test_typing_yes_and_the_code_shows_the_home(demo_on, waiting):
    client = Client()

    client.post(
        "/demo/phone/answer/", {"home": waiting.listing.public_id, "text": f"yes {waiting.code}"}
    )

    assert Listing.objects.get(pk=waiting.listing_id).publication_state == (
        PublicationState.PUBLISHED
    )
    chat = text(client.get(chat_of(waiting)))
    assert "Demo: the home is on To-Let now." in chat
    # Thanked as for a tap, after the owner's words.
    assert chat.index('class="msg mine"') < chat.index("Thank you! Your home is on To-Let now.")


def test_a_wrong_code_is_said_and_changes_nothing(demo_on, waiting):
    client = Client()

    client.post("/demo/phone/answer/", {"home": waiting.listing.public_id, "text": "YES 2345"})

    assert Post.objects.get(pk=waiting.pk).waiting_for_owner
    assert "Demo: that code is not for this number" in text(client.get(chat_of(waiting)))


def test_a_button_of_another_message_is_refused(demo_on, waiting):
    response = Client().post(
        "/demo/phone/answer/",
        {"home": waiting.listing.public_id, "message": 0, "payload": "show_it"},
    )

    assert response.status_code == 404
    assert Post.objects.get(pk=waiting.pk).waiting_for_owner
