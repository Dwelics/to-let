"""The back office for posted homes (ADR-0011): read-only posts; an ops admin may unblock a
poster, with a note, audited. TEST DATA ONLY."""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from apps.core.models import AuditLog
from apps.ops.roles import OPS_ADMIN, REVIEWER
from apps.ops.tests.factories import make_staff
from apps.posting import service
from apps.posting.models import Contributor, Post, Standing
from apps.posting.tests.helpers import person, sent_shared

pytestmark = pytest.mark.django_db


def console(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def test_an_ops_admin_unblocks_a_poster_with_a_note(area):
    poster = person()
    blocked = Contributor.objects.create(
        user=poster, phone_hash=poster.phone_hash, strikes=3, standing=Standing.BLOCKED
    )
    page = reverse("admin:posting_contributor_change", args=[blocked.pk])

    response = console(make_staff(OPS_ADMIN)).post(
        page, {"standing": Standing.GOOD, "strikes": 1, "note": "Wrote to us: a mix-up."}
    )

    assert response.status_code == 302
    blocked.refresh_from_db()
    assert (blocked.standing, blocked.strikes) == (Standing.GOOD, 1)
    assert service.why_not(poster) is None
    row = AuditLog.objects.get(action="posting.standing")
    assert row.changes == {"standing": "good", "strikes": 1}
    assert row.note == "Wrote to us: a mix-up."


def test_posted_homes_are_read_only_and_only_for_ops_admins(area):
    post = sent_shared()
    page = reverse("admin:posting_post_change", args=[post.pk])

    admin = console(make_staff(OPS_ADMIN))
    assert (
        post.listing.public_id
        in admin.get(reverse("admin:posting_post_changelist")).content.decode()
    )
    assert 'name="relation"' not in admin.get(page).content.decode()
    assert admin.post(page, {"relation": "owner"}).status_code == 403
    assert Post.objects.get(pk=post.pk).relation == "tenant"
    assert console(make_staff(REVIEWER)).get(page).status_code == 403
