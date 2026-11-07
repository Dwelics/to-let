"""One guess limit for every staff sign-in page (task P3-I19): the shared count per name, the
backend that applies it to every authenticate() call, and the back office's sign-in form.
The team and review pages' own answers are tested with their APIs; all three pages together
in tests/test_security_baseline.py."""

from __future__ import annotations

import json
import logging
import string
import time
from pathlib import Path

import pytest
from django.contrib.auth import authenticate
from django.core.cache import cache
from django.core.cache.backends.base import BaseCache
from django.core.cache.backends.locmem import LocMemCache
from django.test import Client
from django.urls import reverse

from apps.accounts import staff_signin
from apps.core.models import AuditLog
from apps.ops.tests.factories import make_staff

pytestmark = pytest.mark.django_db

PASSWORD = "x" * 12  # apps/ops/tests/factories.make_staff
LIMIT = staff_signin.FAILURES_PER_NAME
TEAM_WORDS = Path(__file__).resolve().parents[2] / "capture/static/team/copy.generated.js"
FULL_WIDTH = str.maketrans({c: chr(ord(c) + 0xFEE0) for c in string.ascii_lowercase})


class ResettingCache(LocMemCache):
    """Like Django's database and file caches: incr() writes the value again with the default
    time limit (BaseCache.incr), so without touch() a count would forget its hour."""

    incr = BaseCache.incr


def guess(username: str, times: int = 1) -> None:
    for _ in range(times):
        assert authenticate(None, username=username, password="guess") is None


def admin_sign_in(client: Client, username: str, password: str = PASSWORD):
    return client.post(
        reverse("admin:login"),
        {"username": username, "password": password, "next": reverse("admin:index")},
    )


def is_signed_in(client: Client) -> bool:
    return "_auth_user_id" in client.session


def fingerprint(username: str) -> str:
    return staff_signin._key(username).rsplit(":", 1)[1][:12]


class TestTheCount:
    def test_a_wrong_password_counts_and_a_right_one_starts_again(self):
        member = make_staff()
        guess(member.username, 3)
        assert cache.get(staff_signin._key(member.username)) == 3

        assert authenticate(None, username=member.username, password=PASSWORD) == member

        assert cache.get(staff_signin._key(member.username)) is None

    def test_ten_wrong_passwords_lock_the_name_and_then_the_right_one_waits_too(self):
        member = make_staff()
        guess(member.username, LIMIT - 1)
        assert not staff_signin.is_locked(member.username)

        guess(member.username)

        assert staff_signin.is_locked(member.username)
        # The backend refuses: any page that checks a password through authenticate().
        assert authenticate(None, username=member.username, password=PASSWORD) is None
        assert cache.get(staff_signin._key(member.username)) == LIMIT  # refused, not counted

    def test_other_names_are_not_locked(self):
        member, other = make_staff(), make_staff()
        guess(member.username, LIMIT)

        assert authenticate(None, username=other.username, password=PASSWORD) == other

    def test_a_name_without_an_account_is_counted_too(self):
        guess("nobody-here", LIMIT)

        assert staff_signin.is_locked("nobody-here")

    # The last one in full-width letters: they look the same; NFKC makes them plain letters.
    @pytest.mark.parametrize(
        "variant",
        ["STAFF-NAME", " staff-name ", "staff-name".translate(FULL_WIDTH)],
    )
    def test_case_spaces_and_look_alike_letters_share_one_count(self, variant):
        guess("staff-name", LIMIT - 1)

        guess(variant)

        assert staff_signin.is_locked("staff-name")

    def test_the_count_is_kept_under_a_keyed_hash_never_the_name(self, settings):
        key = staff_signin._key("staff-name")
        assert "staff-name" not in key

        settings.PII_HASH_KEY = "another-hash-key-" + "y" * 40

        assert staff_signin._key("staff-name") != key  # a list of names can't undo it

    def test_the_lock_lasts_an_hour_on_caches_that_reset_the_time_on_incr(self, settings):
        settings.CACHES = {
            "default": {
                "BACKEND": f"{__name__}.ResettingCache",
                "LOCATION": "p3-i19",
                "TIMEOUT": 300,  # Django's default time limit
            }
        }
        guess("staff-name", LIMIT)

        stored = cache.make_and_validate_key(staff_signin._key("staff-name"))
        seconds_left = cache._expire_info[stored] - time.time()

        assert staff_signin.is_locked("staff-name")
        assert staff_signin.LOCK_SECONDS - 60 < seconds_left <= staff_signin.LOCK_SECONDS


class TestTheLockIsRecorded:
    def test_logged_once_without_the_name_and_audited_on_the_account(self, caplog):
        member = make_staff()

        with caplog.at_level(logging.WARNING, logger=staff_signin.__name__):
            guess(member.username, LIMIT + 2)

        lines = [r.getMessage() for r in caplog.records if r.name == staff_signin.__name__]
        assert len(lines) == 1
        assert member.username not in lines[0]
        assert fingerprint(member.username) in lines[0]
        rows = AuditLog.objects.filter(action="staff_signin.locked")
        assert [(r.actor_id, r.target_type, r.target_id, r.changes) for r in rows] == [
            (None, "accounts.user", str(member.pk), {"failures": LIMIT})
        ]

    def test_a_name_without_an_account_is_logged_but_not_audited(self, caplog):
        with caplog.at_level(logging.WARNING, logger=staff_signin.__name__):
            guess("nobody-here", LIMIT)

        assert [r.name for r in caplog.records] == [staff_signin.__name__]
        assert "nobody-here" not in caplog.text
        assert not AuditLog.objects.filter(action="staff_signin.locked").exists()


class TestTheBackOfficeSignIn:
    """The Django admin's sign-in page (DJANGO_ADMIN_URL) with our form."""

    def test_a_right_password_signs_in_and_starts_the_count_again(self):
        member = make_staff()
        client = Client()
        admin_sign_in(client, member.username, "guess")

        response = admin_sign_in(client, member.username)

        assert response.status_code == 302
        assert is_signed_in(client)
        assert cache.get(staff_signin._key(member.username)) is None

    def test_ten_wrong_passwords_lock_the_name_with_the_plain_answer(self):
        member = make_staff()
        client = Client()
        for _ in range(LIMIT):
            response = admin_sign_in(client, member.username, "guess")
            assert response.status_code == 200
            assert staff_signin.LOCKED_WORDS not in response.content.decode()

        response = admin_sign_in(client, member.username)  # the right password waits too

        assert response.status_code == 200
        assert staff_signin.LOCKED_WORDS in response.content.decode()
        assert not is_signed_in(client)

    def test_tries_per_address_are_limited(self, settings):
        settings.REST_FRAMEWORK = {
            **settings.REST_FRAMEWORK,
            "DEFAULT_THROTTLE_RATES": {
                **settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
                "staff_signin": "2/hour",
            },
        }
        member = make_staff()
        client = Client()
        admin_sign_in(client, member.username, "guess")
        admin_sign_in(client, member.username, "guess")

        response = admin_sign_in(client, member.username)

        assert staff_signin.ADDRESS_WORDS in response.content.decode()
        assert not is_signed_in(client)
        # Refused before the password was checked: the third try was not counted for the name.
        assert cache.get(staff_signin._key(member.username)) == 2

    def test_the_locked_answer_is_the_copy_decks_english(self):
        line = next(
            row
            for row in TEAM_WORDS.read_text(encoding="utf-8").splitlines()
            if row.strip().startswith('"error.signin_locked":')
        )

        words = json.loads(line.split(":", 1)[1].strip().rstrip(","))

        assert words["en"] == staff_signin.LOCKED_WORDS
