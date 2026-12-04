"""Fixtures for the posting tests (ADR-0011). TEST DATA ONLY."""

from __future__ import annotations

import contextlib
import uuid

import pytest
from botocore.exceptions import ClientError
from django.core.cache import cache

from apps.accounts.otp import MemoryOtpSender
from apps.core import storage
from apps.posting.tests.helpers import make_area


@pytest.fixture(autouse=True)
def _fresh(settings):
    """Login codes go to an in-memory outbox; rate limits start empty; demo mode is off."""
    settings.OTP_SENDER_BACKEND = "apps.accounts.otp.MemoryOtpSender"
    settings.DEMO_MODE = False
    settings.DEMO_KEY = ""
    MemoryOtpSender.outbox.clear()
    cache.clear()
    yield
    MemoryOtpSender.outbox.clear()
    cache.clear()


@pytest.fixture
def area():
    """HSR Sector 2, with a shape around the test homes."""
    return make_area()


@pytest.fixture
def media_bucket(settings):
    """A fresh, empty bucket for one test, removed afterwards (as apps/media/tests does)."""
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
