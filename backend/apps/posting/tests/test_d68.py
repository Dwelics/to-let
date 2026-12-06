"""The owner's 15 asks (D-68), Post a home's side: the place box with a typed house number, the
review with Change before Send, Send that answers at once (the photos and checks in a job), a
video that moves its post on the moment it is ready, "your home is live" on WhatsApp, the eye and
Premium on the owner's page. TEST DATA ONLY: made-up people and homes."""

from __future__ import annotations

from unittest import mock

import pytest
from django.contrib.gis.geos import Point

from apps.listings.models import PublicationState
from apps.listings.tests.factories import make_locality
from apps.media.models import MediaKind
from apps.media.signals import media_ready
from apps.media.tests.factories import make_media
from apps.outbox import messages
from apps.outbox.models import OutboxMessage
from apps.posting import service
from apps.posting.models import Relation
from apps.posting.tests.helpers import basics, owner_post, person, signed_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def kora():
    return make_locality(
        name="Koramangala",
        slug="koramangala-560095",
        name_kn="ಕೋರಮಂಗಲ",
        pincode="560095",
        kind="suburb",
        point=Point(77.6245, 12.9352, srid=4326),
    )


def test_an_area_that_is_a_point_is_a_place_for_a_post(kora):
    post = service.start(person(), basics(lat=None, lng=None, area=kora.slug))
    home = post.listing.home
    assert home.locality == kora
    assert (round(home.location.x, 4), round(home.location.y, 4)) == (77.6245, 12.9352)


def test_the_phones_place_in_bengaluru_finds_the_nearest_area(kora):
    post = service.start(person(), basics(lat=12.936, lng=77.626))
    assert post.listing.home.locality == kora


def test_a_place_outside_india_is_refused_and_a_far_one_inside_finds_its_nearest_place(kora):
    with pytest.raises(service.PostError, match="out_of_area"):
        service.start(person(), basics(lat=25.2, lng=55.27))  # Dubai
    # ~40 km from Koramangala, nothing nearer: the nearest place anywhere in India (D-69).
    far = service.start(person(), basics(lat=12.62, lng=77.48))
    assert far.listing.home.locality == kora


def test_the_typed_house_number_is_kept_encrypted(kora, area):
    post = service.start(person(), basics(address="12, 5th Cross, 4th Block"))
    post.listing.home.refresh_from_db()
    assert post.listing.home.address == "12, 5th Cross, 4th Block"
    too_long = basics(address="x" * (service.MAX_ADDRESS + 1))
    assert service.check_basics(too_long) == {"address": "address"}


def test_the_typed_words_find_the_area_without_the_script(kora, area):
    user = person()
    client = signed_in(user)
    answer = client.post(
        "/post/new/?as=owner",
        {
            "as": "owner",
            "where": "kora",
            "home_type": "apartment",
            "bhk": "2bhk",
            "listing_type": "rent",
            "amount": "26000",
            "free": "now",
        },
    )
    assert answer.status_code == 303
    assert user.posts.get().listing.home.locality == kora


def test_the_review_shows_every_answer_and_change_opens_that_question(area):
    user = person()
    post = owner_post(user)
    client = signed_in(user)
    page = client.get(f"/post/{post.listing.public_id}/finish/").content.decode()
    assert "Check your home" in page
    assert f"/post/{post.listing.public_id}/edit/?at=money" in page
    assert "₹18,000 a month" in page
    edit = client.get(f"/post/{post.listing.public_id}/edit/?at=money").content.decode()
    assert 'data-start="2"' in edit  # place, home, money: the third question
    assert 'value="18000"' in edit


def test_a_change_before_send_is_saved_and_after_send_refused(area):
    user = person()
    post = owner_post(user)
    service.update_basics(post, basics(amount=21000))
    post.listing.refresh_from_db()
    assert post.listing.rent_amount == 21000
    service.send(post)
    with pytest.raises(service.PostError, match="already_sent"):
        service.update_basics(post, basics(amount=25000))


def test_the_websites_send_answers_at_once_and_leaves_the_checks_to_a_job(
    area, django_capture_on_commit_callbacks
):
    user = person()
    post = owner_post(user)
    client = signed_in(user)
    with (
        mock.patch("apps.posting.tasks.queue_advance") as queued,
        django_capture_on_commit_callbacks(execute=True),
    ):
        answer = client.post(
            f"/post/{post.listing.public_id}/finish/",
            {"show_number": "yes", "weekly": "yes"},
        )
    assert answer.status_code == 303
    post.refresh_from_db()
    assert post.sent_at is not None
    assert post.listing.publication_state == PublicationState.DRAFT  # the job moves it on
    queued.assert_called_once_with(post.pk)


def test_a_video_ready_moves_its_sent_post_on_at_once(area, django_capture_on_commit_callbacks):
    post = owner_post()
    service.send(post, advance_now=False)
    clip = make_media(post.listing, kind=MediaKind.CLIP, uploaded_by=post.poster)
    with (
        mock.patch("apps.posting.tasks.queue_advance") as queued,
        django_capture_on_commit_callbacks(execute=True),
    ):
        media_ready.send(sender=type(clip), media=clip)
    queued.assert_called_once_with(post.pk)


def test_the_status_page_looks_again_every_3_seconds_while_checking(area):
    user = person()
    post = owner_post(user)
    service.send(post, advance_now=False)
    page = signed_in(user).get(f"/post/{post.listing.public_id}/").content.decode()
    assert '<meta http-equiv="refresh" content="3">' in page


def test_an_owner_hears_their_home_is_live_with_its_link_and_premium(area, settings):
    settings.SITE_URL = "https://to-let.example"
    post = owner_post()
    service.send(post)
    post.listing.refresh_from_db()
    assert post.listing.publication_state == PublicationState.PUBLISHED
    message = OutboxMessage.objects.get(template=messages.POSTER_LIVE)
    assert message.params["link"].endswith(f"/homes/{post.listing.public_id}/")
    assert message.params["premium"].endswith(f"/premium/?home={post.listing.public_id}")


def test_a_shown_home_shows_its_views_and_premium_to_its_owner(area):
    user = person()
    post = owner_post(user)
    service.send(post)
    page = signed_in(user).get(f"/post/{post.listing.public_id}/").content.decode()
    assert "No views yet" in page
    assert f"/premium/?home={post.listing.public_id}" in page


def test_the_premium_page_names_the_owners_home_and_asks_on_whatsapp(area, settings):
    settings.WHATSAPP_PUBLIC_NUMBER = "919900000000"
    settings.PREMIUM_PRICE_RUPEES = 499
    user = person()
    post = owner_post(user)
    page = signed_in(user).get(f"/premium/?home={post.listing.public_id}").content.decode()
    assert "Premium" in page
    assert "₹499 for 7 days" in page
    assert "https://wa.me/919900000000?text=" in page
    stranger = signed_in(person()).get(f"/premium/?home={post.listing.public_id}")
    assert "2 BHK" not in stranger.content.decode()  # someone else's home is not named


def test_a_shared_home_shown_at_once_gets_no_poster_live(area):
    """The owner of a shared home heard "on To-Let now" in the reply to their yes already."""
    from apps.posting.tests.helpers import sent_shared

    post = sent_shared(Relation.TENANT)
    service.answer_from_button(post, messages.SHOW_IT)
    assert not OutboxMessage.objects.filter(template=messages.POSTER_LIVE).exists()


def test_the_homes_own_pincode_is_kept_else_its_areas(kora):
    typed = service.start(person(), basics(lat=None, lng=None, area=kora.slug, pincode="560034"))
    assert typed.listing.home.pincode == "560034"
    blank = service.start(person(), basics(lat=None, lng=None, area=kora.slug))
    assert blank.listing.home.pincode == "560095"  # Koramangala's
    assert service.check_basics(basics(pincode="12345")) == {"pincode": "pincode"}
    assert service.check_basics(basics(pincode="912345")) == {"pincode": "pincode"}
