"""'Tell me when one comes' saves the wish after the phone code (P4-I14, M10). TEST DATA ONLY."""

from __future__ import annotations

import re

import pytest
from django.test import Client

from apps.accounts import deletion
from apps.accounts.models import User
from apps.accounts.otp import MemoryOtpSender
from apps.core.models import AuditLog
from apps.ops.roles import FIELD_TEAM, OPS_ADMIN
from apps.ops.tests.factories import make_staff
from apps.privacy.models import ConsentPurpose
from apps.seeker import contact
from apps.seeker.models import SavedSearch

pytestmark = pytest.mark.django_db

SEEKER_PHONE = "9811122233"
QUERY = "type=rent&bhk=2bhk&max=15000"


def text(response) -> str:
    return response.content.decode()


def seeker(phone: str = SEEKER_PHONE) -> User:
    return User.objects.create_user(username=f"u-test-{phone[-4:]}", phone=phone)


def signed_in(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def through_the_code(client: Client, query: str = QUERY, work: str = "") -> object:
    """The wish, then the number, then the code from the (in-memory) SMS."""
    wish = client.post(f"/tell-me/?{query}", {"yes": "1", "work": work})
    assert wish.status_code == 303
    assert wish["Location"] == f"/tell-me/phone/?{query}"
    sent = client.post(wish["Location"], {"phone": SEEKER_PHONE})
    assert sent.status_code == 303
    assert sent["Location"] == f"/tell-me/code/?{query}"
    page = text(client.get(sent["Location"]))
    notice = re.search(r'name="notice" value="([^"]*)"', page).group(1)
    return client.post(
        sent["Location"], {"code": MemoryOtpSender.outbox[-1].code, "notice": notice}
    )


def test_no_match_offers_tell_me_when_one_comes():
    body = text(Client().get(f"/homes/?{QUERY}"))

    assert re.findall(r"<a [^>]*data-main[^>]*>", body) == [
        f'<a class="btn btn-primary" href="/tell-me/?{QUERY.replace("&", "&amp;")}" data-main>'
    ]


def test_the_wish_page_asks_for_a_yes_that_is_never_ticked_for_them():
    response = Client().get(f"/tell-me/?{QUERY}")

    body = text(response)
    assert "Tell me when one comes" in body
    assert "2 BHK · Rent up to ₹15,000" in body
    assert "Step 1 of 3" in body
    assert 'type="checkbox" id="yes" name="yes" value="1">' in body  # not "checked"
    assert "Yes, send me a WhatsApp message when a matching home comes." in body
    assert "Where do you work? (you may skip this)" in body
    assert "no-store" in response["Cache-Control"]


def test_without_the_yes_nothing_is_saved_or_sent():
    response = Client().post(f"/tell-me/?{QUERY}", {"work": "Agara"})

    assert "Tick &quot;Yes&quot; so that we can send you the message." in text(response)
    assert 'value="Agara"' in text(response)  # what they typed stays
    assert not MemoryOtpSender.outbox
    assert not SavedSearch.objects.exists()


def test_after_the_code_the_wish_is_saved_with_the_seekers_yes():
    client = Client()

    done = through_the_code(client, work="  Agara   Lake  ")

    wish = SavedSearch.objects.get()
    assert done.status_code == 303
    assert done["Location"] == f"/my-searches/?saved={wish.public_id}"
    assert (wish.listing_type, wish.bhk, wish.max_amount, wish.work_place) == (
        "rent",
        "2bhk",
        15000,
        "Agara Lake",
    )
    assert wish.query == QUERY
    assert wish.consent.purpose == ConsentPurpose.SEEKER_ALERTS
    assert wish.consent.method == "in_app"
    assert wish.consent.notice_version == "seeker-alerts-v1"
    assert wish.user.phone_hash == User.hash_for(SEEKER_PHONE)
    page = text(client.get(done["Location"]))
    assert (
        "Saved. We will send a WhatsApp message to 98111 22233 when a matching home comes." in page
    )
    assert "2 BHK · Rent up to ₹15,000" in page
    assert AuditLog.objects.filter(action="seeker.alert_saved").count() == 1


def test_the_phone_steps_need_the_wish_first():
    response = Client().get(f"/tell-me/phone/?{QUERY}")

    assert response.status_code == 303
    assert response["Location"] == f"/tell-me/?{QUERY}"


def test_signed_in_the_wish_is_saved_at_once_and_only_once():
    client = signed_in(seeker())

    first = client.post(f"/tell-me/?{QUERY}", {"yes": "1"})
    second = client.post(f"/tell-me/?{QUERY}&page=3", {"yes": "1", "work": "Bellandur"})

    assert first.status_code == second.status_code == 303
    wish = SavedSearch.objects.get()  # one wish per search per person
    assert wish.work_place == "Bellandur"
    assert not MemoryOtpSender.outbox  # no code needed: already signed in
    assert "Step 1 of 3" not in text(client.get(f"/tell-me/?{QUERY}"))


def test_stop_ends_the_wish_and_with_none_left_the_yes_too():
    person = seeker()
    client = signed_in(person)
    client.post(f"/tell-me/?{QUERY}", {"yes": "1"})
    client.post("/tell-me/?type=lease", {"yes": "1"})
    first, second = SavedSearch.objects.order_by("pk")

    client.post(f"/my-searches/{first.public_id}/stop/")
    assert person.consents.active().filter(purpose=ConsentPurpose.SEEKER_ALERTS).exists()
    response = client.post(f"/my-searches/{second.public_id}/stop/")

    assert response.status_code == 303
    assert response["Location"] == "/my-searches/?stopped=1"
    assert SavedSearch.objects.filter(stopped_at=None).count() == 0
    assert not person.consents.active().filter(purpose=ConsentPurpose.SEEKER_ALERTS).exists()
    assert "Stopped. We will not send messages for that search." in text(
        client.get(response["Location"])
    )


def test_nobody_can_stop_someone_elses_wish():
    owner_of_wish = seeker()
    signed_in(owner_of_wish).post(f"/tell-me/?{QUERY}", {"yes": "1"})
    wish = SavedSearch.objects.get()

    signed_in(seeker("9811122299")).post(f"/my-searches/{wish.public_id}/stop/")
    Client().post(f"/my-searches/{wish.public_id}/stop/")

    wish.refresh_from_db()
    assert wish.is_active


def test_my_searches_shows_nothing_to_someone_not_signed_in():
    signed_in(seeker()).post(f"/tell-me/?{QUERY}", {"yes": "1"}, follow=False)

    body = text(Client().get("/my-searches/"))

    assert "You have no saved searches now." in body
    assert "2 BHK" not in body


def test_deleting_the_account_stops_the_wishes_and_forgets_the_work_place():
    person = seeker()
    signed_in(person).post(f"/tell-me/?{QUERY}", {"yes": "1", "work": "Agara"})

    deletion.delete_account(person)

    wish = SavedSearch.objects.get()
    assert not wish.is_active
    assert wish.work_place == ""


def test_the_back_office_lists_the_wishes_for_ops_admins_only():
    signed_in(seeker()).post(f"/tell-me/?{QUERY}", {"yes": "1", "work": "Agara"})
    url = "/admin/seeker/savedsearch/"

    ops = signed_in(make_staff(OPS_ADMIN))
    field = signed_in(make_staff(FIELD_TEAM))

    page = ops.get(url)
    assert page.status_code == 200
    assert "2 BHK · Rent up to ₹15,000" in text(page)
    assert "Agara" in text(page)
    assert SEEKER_PHONE not in text(page)
    assert field.get(url).status_code == 403


def test_the_same_search_is_the_same_wish():
    person = seeker()

    a = contact.save_wish(person, "bhk=2bhk&max=15000&type=rent")
    b = contact.save_wish(person, "type=rent&bhk=2bhk&max=15000&page=2&junk=1")

    assert a.pk == b.pk
