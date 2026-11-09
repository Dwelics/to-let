"""The laptop start page at `/` (apps/core/start_page.py)."""

from __future__ import annotations

import re

import pytest
from django.test import Client
from django.urls import reverse

from apps.listings.models import PublicationState
from apps.listings.tests.factories import make_listing_in

pytestmark = pytest.mark.django_db  # the seeker card lists the homes seekers may see


@pytest.fixture
def laptop(settings):
    settings.DEBUG = True


def test_on_a_laptop_the_start_page_links_every_staff_screen(laptop):
    response = Client().get("/")

    assert response.status_code == 200
    body = response.content.decode()
    for name in ("team-app", "review-app", "seeker-find", "admin:index", "healthz", "readyz"):
        assert f'href="{reverse(name)}"' in body, name
    assert "Seeker" in body
    assert "No home is shown yet" in body  # never a dead link
    assert '<meta name="robots" content="noindex">' in body


def test_on_a_laptop_the_start_page_links_the_homes_seekers_may_see(laptop):
    shown = make_listing_in(PublicationState.PUBLISHED)
    hidden = make_listing_in(PublicationState.IN_REVIEW)

    body = Client().get("/").content.decode()

    assert f'href="{reverse("seeker-home", args=[shown.public_id])}"' in body
    assert hidden.public_id not in body


def test_anywhere_else_the_address_is_a_plain_not_found(settings):
    settings.DEBUG = False

    response = Client().get("/")

    assert response.status_code == 404
    assert reverse("admin:index") not in response.content.decode()  # never printed


def test_the_page_carries_a_strict_policy_and_nothing_inline(laptop):
    response = Client().get("/")
    policy = response["Content-Security-Policy"]
    rules = {part.split()[0]: part.split()[1:] for part in policy.split(";") if part.strip()}

    assert rules["default-src"] == ["'none'"]  # no scripts, frames or connections at all
    assert rules["style-src"] == ["'self'"]
    assert rules["frame-ancestors"] == ["'none'"]
    assert "unsafe-inline" not in policy
    body = response.content.decode()
    assert "<script" not in body
    assert "<style" not in body
    assert not re.search(r"\sstyle=", body)
    assert not re.search(r"\son[a-z]+=", body)  # no inline event handlers


def test_it_only_answers_get(laptop):
    assert Client().post("/").status_code == 405
