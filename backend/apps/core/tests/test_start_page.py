"""The laptop start page at `/` (apps/core/start_page.py)."""

from __future__ import annotations

import re

import pytest
from django.test import Client
from django.urls import reverse


@pytest.fixture
def laptop(settings):
    settings.DEBUG = True


def test_on_a_laptop_the_start_page_links_every_staff_screen(laptop):
    response = Client().get("/")

    assert response.status_code == 200
    body = response.content.decode()
    for name in ("team-app", "review-app", "admin:index", "healthz", "readyz"):
        assert f'href="{reverse(name)}"' in body, name
    assert "Seeker" in body  # said to come next (P4), never a dead link
    assert '<meta name="robots" content="noindex">' in body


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
