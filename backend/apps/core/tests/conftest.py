import contextlib
import uuid

import pytest
from botocore.exceptions import ClientError

from apps.core import storage


def _delete_bucket(name: str) -> None:
    client = storage.s3_client()
    for item in client.list_objects_v2(Bucket=name).get("Contents", []):
        client.delete_object(Bucket=name, Key=item["Key"])
    client.delete_bucket(Bucket=name)


@pytest.fixture
def new_bucket_name():
    """A unique bucket name that does not exist yet; a bucket made with it is removed after."""
    name = f"tolet-test-{uuid.uuid4().hex[:12]}"
    yield name
    # ClientError here just means the test never created the bucket.
    with contextlib.suppress(ClientError):
        _delete_bucket(name)


@pytest.fixture
def media_bucket(settings, new_bucket_name):
    """A fresh, empty media bucket for one test (also set as S3_MEDIA_BUCKET)."""
    storage.ensure_bucket(new_bucket_name)
    settings.S3_MEDIA_BUCKET = new_bucket_name
    return new_bucket_name
