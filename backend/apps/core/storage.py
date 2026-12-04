"""Object storage over the S3 API.

Dev uses RustFS in Docker (ADR-0001). Production will use Cloudflare R2 or AWS S3,
chosen at deploy time (D-15). Only this module builds S3 clients, so changing the
provider is a settings change, not a code change. A thin boto3 adapter on purpose
(ADR-0004): django-storages had no release since April 2025 and lists Django <= 5.1.

Two addresses for the same storage:
- S3_ENDPOINT_URL: how the server reaches it (in Docker: http://storage:9000);
- S3_PUBLIC_ENDPOINT_URL: how phones and browsers reach it (dev: http://localhost:9000).
  Presigned URLs are signed for the host they name, so links for people are signed with this one.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from datetime import timedelta
from functools import lru_cache
from typing import BinaryIO

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from django.conf import settings

_MISSING_BUCKET_CODES = {"404", "NoSuchBucket", "NotFound"}
_MISSING_OBJECT_CODES = {"404", "NoSuchKey", "NotFound"}
_CHUNK = 1024 * 1024
# Browsers may only upload (PUT, with the Content-Type the URL was signed for) and read (GET).
CORS_METHODS = ["PUT", "GET"]
CORS_MAX_AGE_SECONDS = 3600


class ObjectTooLargeError(Exception):
    """The stored object is bigger than the caller allows. Nothing more is read."""


def s3_client():
    """Return the shared boto3 S3 client for the configured provider.

    One client is reused per configuration: boto3 clients are thread-safe and slow to
    create, and a new client per call would leak connection pools.
    """
    return _client_for(settings.S3_ENDPOINT_URL)


def public_s3_client():
    """The client that signs URLs for phones and browsers (never used for server calls)."""
    return _client_for(settings.S3_PUBLIC_ENDPOINT_URL or settings.S3_ENDPOINT_URL)


def _client_for(endpoint_url: str):
    return _cached_client(
        endpoint_url or None,
        settings.S3_REGION,
        settings.S3_ACCESS_KEY_ID,
        settings.S3_SECRET_ACCESS_KEY,
        settings.S3_ADDRESSING_STYLE,
    )


@lru_cache(maxsize=4)
def _cached_client(
    endpoint_url: str | None,
    region: str,
    access_key_id: str,
    secret_access_key: str,
    addressing_style: str,
):
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=region,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": addressing_style},
            connect_timeout=3,
            read_timeout=10,
            retries={"mode": "standard", "total_max_attempts": 2},
            # Send checksums only when an API needs them: works across S3-compatible stores.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def check_bucket(bucket: str | None = None) -> None:
    """Raise if the bucket is missing or the storage service cannot be reached."""
    s3_client().head_bucket(Bucket=bucket or settings.S3_MEDIA_BUCKET)


def ensure_bucket(bucket: str | None = None) -> bool:
    """Create the bucket if it is missing. Return True when it was created now."""
    name = bucket or settings.S3_MEDIA_BUCKET
    client = s3_client()
    try:
        client.head_bucket(Bucket=name)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") not in _MISSING_BUCKET_CODES:
            raise
        extra = {}
        if settings.S3_REGION not in {"", "us-east-1"}:
            extra["CreateBucketConfiguration"] = {"LocationConstraint": settings.S3_REGION}
        client.create_bucket(Bucket=name, **extra)
        return True
    return False


def configure_cors(origins: list[str], bucket: str | None = None) -> None:
    """Let these web origins upload and read directly (bucket CORS). No origins = no browser
    access. Bucket rules, not RustFS's server-wide switch: that one allows every method."""
    name = bucket or settings.S3_MEDIA_BUCKET
    client = s3_client()
    if not origins:
        client.delete_bucket_cors(Bucket=name)
        return
    rule = {
        "AllowedOrigins": list(origins),
        "AllowedMethods": CORS_METHODS,
        "AllowedHeaders": ["content-type"],
        "ExposeHeaders": ["ETag"],
        "MaxAgeSeconds": CORS_MAX_AGE_SECONDS,
    }
    client.put_bucket_cors(Bucket=name, CORSConfiguration={"CORSRules": [rule]})


# --- Objects --------------------------------------------------------------------------------


def presigned_upload_url(
    key: str, *, content_type: str, content_length: int, expires: timedelta
) -> str:
    """A URL a phone or browser can PUT exactly one file to. The type and the size are part
    of the signature, so a different file (or a bigger one) is refused by the storage."""
    return public_s3_client().generate_presigned_url(
        "put_object",
        Params={
            "Bucket": settings.S3_MEDIA_BUCKET,
            "Key": key,
            "ContentType": content_type,
            "ContentLength": content_length,
        },
        ExpiresIn=int(expires.total_seconds()),
    )


def presigned_download_url(
    key: str, *, expires: timedelta, cache_control: str | None = None
) -> str:
    """A URL a phone or browser can GET one file from. `cache_control` (e.g. "private,
    no-store") becomes the answer's Cache-Control header (S3's response-cache-control, part of
    the signature), so the browser does not keep a private picture after the screen closes."""
    params = {"Bucket": settings.S3_MEDIA_BUCKET, "Key": key}
    if cache_control:
        params["ResponseCacheControl"] = cache_control
    return public_s3_client().generate_presigned_url(
        "get_object", Params=params, ExpiresIn=int(expires.total_seconds())
    )


def object_size(key: str) -> int | None:
    """Size in bytes, or None if there is no such object."""
    try:
        response = s3_client().head_object(Bucket=settings.S3_MEDIA_BUCKET, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in _MISSING_OBJECT_CODES:
            return None
        raise
    return response["ContentLength"]


def object_modified(key: str):
    """When the object was last written (an aware datetime), or None if there is no such object."""
    try:
        response = s3_client().head_object(Bucket=settings.S3_MEDIA_BUCKET, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in _MISSING_OBJECT_CODES:
            return None
        raise
    return response["LastModified"]


def download(key: str, destination: BinaryIO, *, max_bytes: int, hasher=None) -> int:
    """Copy an object into `destination` (feeding `hasher` on the way). Raises ObjectTooLargeError
    as soon as more than `max_bytes` arrive. Returns the number of bytes."""
    response = s3_client().get_object(Bucket=settings.S3_MEDIA_BUCKET, Key=key)
    total = 0
    with closing(response["Body"]) as body:
        for chunk in body.iter_chunks(chunk_size=_CHUNK):
            total += len(chunk)
            if total > max_bytes:
                raise ObjectTooLargeError(f"{key} is larger than {max_bytes} bytes")
            if hasher is not None:
                hasher.update(chunk)
            destination.write(chunk)
    return total


def upload(key: str, body: bytes | BinaryIO, *, content_type: str) -> None:
    s3_client().put_object(
        Bucket=settings.S3_MEDIA_BUCKET, Key=key, Body=body, ContentType=content_type
    )


def delete(keys: Iterable[str]) -> None:
    """Delete objects; a missing one is fine (S3 delete is idempotent)."""
    client = s3_client()
    for key in keys:
        client.delete_object(Bucket=settings.S3_MEDIA_BUCKET, Key=key)
