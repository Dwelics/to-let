import contextlib
import itertools
import uuid

import pytest
from botocore.exceptions import ClientError
from django.contrib.auth.models import Group
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.core import storage
from apps.listings.tests.factories import make_listing
from apps.ops.roles import ROLES
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord


@pytest.fixture(autouse=True)
def _empty_rate_limit_counters():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def media_bucket(settings):
    """A fresh, empty bucket for one test, removed afterwards. Links are signed for the
    storage's address INSIDE Docker, so the test (inside Docker too) can use them."""
    name = f"tolet-test-{uuid.uuid4().hex[:12]}"
    storage.ensure_bucket(name)
    settings.S3_MEDIA_BUCKET = name
    settings.S3_PUBLIC_ENDPOINT_URL = settings.S3_ENDPOINT_URL
    yield name
    with contextlib.suppress(ClientError):
        client = storage.s3_client()
        for item in client.list_objects_v2(Bucket=name).get("Contents", []):
            client.delete_object(Bucket=name, Key=item["Key"])
        client.delete_bucket(Bucket=name)


def bucket_keys(bucket: str) -> set[str]:
    listing = storage.s3_client().list_objects_v2(Bucket=bucket)
    return {item["Key"] for item in listing.get("Contents", [])}


@pytest.fixture
def user(django_user_model):
    """Make users on demand: user(), user(is_staff=True), ..."""
    numbers = itertools.count(1)

    def make(**fields):
        return django_user_model.objects.create_user(username=f"u-media-{next(numbers)}", **fields)

    return make


@pytest.fixture
def staff(user):
    """A staff member with every role (apps/ops/roles.py); apps/ops/tests check each role."""
    member = user(is_staff=True)
    member.groups.set(Group.objects.filter(name__in=ROLES))
    return member


@pytest.fixture
def owner(user):
    return user()


@pytest.fixture
def listing(owner):
    """A board listing whose owner has an account and agreed to photos/videos (on a call)."""
    listing = make_listing()
    listing.lister.user = owner
    listing.lister.save(update_fields=["user"])
    give_media_consent(listing)
    return listing


def give_media_consent(listing) -> ConsentRecord:
    return ConsentRecord.objects.create(
        lister=listing.lister,
        listing=listing,
        purpose=ConsentPurpose.MEDIA_CAPTURE,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="media-call-v1",
    )


@pytest.fixture
def api():
    return APIClient()
