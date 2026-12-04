import contextlib
import uuid

import pytest
from botocore.exceptions import ClientError
from django.core.cache import cache

from apps.core import storage


@pytest.fixture(autouse=True)
def _empty_cache():
    cache.clear()
    yield
    cache.clear()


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
