"""Try To-Let's tour (ADR-0011 §4): five steps that follow the visitor's own home, a ribbon on
every page that names the step, and the review screen opening that home. TEST DATA ONLY."""

from __future__ import annotations

import re

import pytest
from django.http import HttpResponse
from django.test import Client

from apps.demo import tour
from apps.demo.staff import screen_of
from apps.outbox import messages
from apps.posting import service
from apps.posting.models import Contributor, Relation, Standing
from apps.posting.tests.helpers import make_area, person, sent_shared

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo_on(settings):
    settings.DEMO_MODE = True
    settings.DEMO_KEY = ""
    return settings


def text(response) -> str:
    return response.content.decode()


def states(page: str) -> list[tuple[str, str]]:
    return re.findall(r'data-step="(\w+)" data-state="(\w+)"', page)


def on_tour(client: Client, post=None, *, seen=("find",)) -> Client:
    """As if this browser had opened the steps in `seen` and sent `post`."""
    response = HttpResponse()
    tour.save(response, {"post": post.listing.public_id if post else "", "seen": list(seen)})
    client.cookies[tour.COOKIE] = response.cookies[tour.COOKIE].value
    return client


def checked_poster():
    """A poster with 2 strikes: the checks send each of their homes to a person first."""
    poster = person()
    Contributor.objects.create(
        user=poster, phone_hash=poster.phone_hash, strikes=2, standing=Standing.CHECKED
    )
    return poster


def test_the_try_page_is_a_tour_with_step_one_to_do(demo_on):
    page = text(Client().get("/demo/"))

    assert states(page) == [
        ("find", "now"),
        ("post", "later"),
        ("owner", "later"),
        ("review", "later"),
        ("live", "later"),
    ]
    assert page.count("data-tour-go=") == 1  # one blue button: the step to do now
    assert 'href="/demo/tour/find/" data-tour-go="find"' in page
    assert "Step 1 of 5" in page
    assert "data-tour-reset" not in page  # nothing to start again yet
    assert "Demo · sample homes · " in page  # the ribbon: the way back here from every page


def test_the_tour_does_not_exist_outside_demo_mode(settings):
    settings.DEMO_MODE = False

    assert Client().get("/demo/tour/find/").status_code == 404
    assert Client().post("/demo/tour/reset/").status_code == 404


def test_opening_the_homes_ticks_step_one_and_the_ribbon_names_step_two(demo_on):
    client = Client()

    opened = client.get("/demo/tour/find/")
    page = text(client.get("/demo/"))
    watch = text(client.get("/"))

    assert opened.status_code == 302
    assert opened["Location"] == "/"
    assert states(page)[:2] == [("find", "done"), ("post", "now")]
    assert 'href="/demo/tour/post/" data-tour-go="post"' in page
    assert "Demo tour · step 2 of 5 · " in watch
    assert "Post a home you saw" in watch
    assert "data-tour-reset" in page


def test_the_post_step_opens_post_a_home_as_a_neighbour(demo_on):
    response = Client().get("/demo/tour/post/")

    assert response["Location"] == "/post/phone/?as=neighbour"


def test_the_tour_follows_the_visitors_own_home(demo_on):
    make_area()
    post = sent_shared(Relation.NEIGHBOUR)
    client = on_tour(Client(), post)
    home = post.listing.public_id

    asked = text(client.get("/demo/"))
    to_phone = client.get("/demo/tour/owner/")
    service.answer_from_button(post, messages.SHOW_IT)  # nothing unusual: shown at once
    shown = text(client.get("/demo/"))
    to_home = client.get("/demo/tour/live/")
    done = text(client.get("/demo/"))

    assert states(asked)[1:3] == [("post", "done"), ("owner", "now")]
    assert to_phone["Location"] == f"/demo/phone/?home={home}"
    assert states(shown)[2:] == [("owner", "done"), ("review", "done"), ("live", "now")]
    assert "Nothing looked unusual, so it was shown at once" in shown
    assert to_home["Location"] == f"/homes/{home}/"
    assert [state for _step, state in states(done)] == ["done"] * 5
    assert "data-tour-done" in done
    assert "Demo tour · all done" in done


def test_a_home_a_person_checks_opens_in_the_review_screen(demo_on):
    make_area()
    post = sent_shared(Relation.NEIGHBOUR, user=checked_poster())
    service.answer_from_button(post, messages.SHOW_IT)  # to a person: the poster has strikes
    client = on_tour(Client(), post)
    home = post.listing.public_id

    page = text(client.get("/demo/"))
    signed_in = client.post("/demo/sign-in/reviewer/", {"home": home})
    after = text(client.get("/demo/"))  # a new session: the tour is still there
    plain = Client().post("/demo/sign-in/reviewer/", {"home": "../x?y"})

    assert states(page)[3] == ("review", "now")
    assert f'<input type="hidden" name="home" value="{home}">' in page
    assert signed_in["Location"] == f"{screen_of('reviewer')}#home={home}"
    assert states(after)[3] == ("review", "now")
    assert plain["Location"] == screen_of("reviewer")


def test_the_owner_saying_no_offers_step_two_again(demo_on):
    make_area()
    post = sent_shared(Relation.NEIGHBOUR)
    service.answer_from_button(post, messages.NOT_FREE)

    page = text(on_tour(Client(), post).get("/demo/"))

    assert states(page)[1] == ("post", "now")
    assert "The owner said no, so the home is not shown. Post another one." in page


def test_start_again_forgets_the_tour(demo_on):
    client = Client()
    client.get("/demo/tour/find/")

    response = client.post("/demo/tour/reset/")

    assert response.status_code == 302
    assert states(text(client.get("/demo/")))[0] == ("find", "now")


def test_a_forged_tour_cookie_is_no_tour(demo_on):
    client = Client()
    client.cookies[tour.COOKIE] = '{"post": "abc123def456", "seen": ["find"]}:forged'

    assert states(text(client.get("/demo/")))[0] == ("find", "now")
