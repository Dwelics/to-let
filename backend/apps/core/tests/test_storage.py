"""Object storage over the S3 API (RustFS in dev): behaviour later tasks rely on."""

import hashlib
import urllib.error
import urllib.request
from datetime import timedelta
from io import BytesIO, StringIO

import pytest
from botocore.exceptions import ClientError
from django.conf import settings
from django.core.management import call_command

from apps.core import storage

pytestmark = pytest.mark.integration


def send(url: str, *, method: str = "GET", data: bytes | None = None, **headers):
    """(status, headers) of one request; errors are answers too."""
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers


def preflight(bucket: str, origin: str, method: str = "PUT"):
    return send(
        f"{settings.S3_ENDPOINT_URL}/{bucket}/any/key",
        method="OPTIONS",
        Origin=origin,
        **{
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "content-type",
        },
    )


def test_bucket_cors_lets_only_our_pages_upload(media_bucket):
    storage.configure_cors(["http://localhost:8000"], media_bucket)

    status, headers = preflight(media_bucket, "http://localhost:8000")
    assert status == 200
    assert headers["Access-Control-Allow-Origin"] == "http://localhost:8000"
    assert set(headers["Access-Control-Allow-Methods"].replace(" ", "").split(",")) == {
        "PUT",
        "GET",
    }
    assert preflight(media_bucket, "https://evil.example")[0] == 403
    assert preflight(media_bucket, "http://localhost:8000", method="DELETE")[0] == 403


def test_no_origins_means_no_browser_access(media_bucket):
    storage.configure_cors(["http://localhost:8000"], media_bucket)

    storage.configure_cors([], media_bucket)

    status, headers = preflight(media_bucket, "http://localhost:8000")
    assert "Access-Control-Allow-Origin" not in headers
    assert status in {200, 403}


def test_links_for_phones_are_signed_for_the_public_address(settings, media_bucket):
    settings.S3_PUBLIC_ENDPOINT_URL = "http://localhost:9000"
    url = storage.presigned_upload_url(
        "smoke/public.txt",
        content_type="text/plain",
        content_length=9,
        expires=timedelta(minutes=1),
    )
    assert url.startswith("http://localhost:9000/")
    # Inside Docker, "localhost:9000" is not the storage: send the request to the storage
    # container, with the Host header a phone on this laptop would send.
    internal = url.replace("http://localhost:9000", settings.S3_ENDPOINT_URL, 1)
    plain_text = {"Content-Type": "text/plain"}

    as_phone = send(internal, method="PUT", data=b"namaskara", Host="localhost:9000", **plain_text)
    other_host = send(internal, method="PUT", data=b"namaskara", **plain_text)

    assert as_phone[0] == 200
    assert other_host[0] == 403  # the signature names localhost:9000, not storage:9000


def test_object_helpers(media_bucket):
    storage.upload("a/b.txt", b"hello world", content_type="text/plain")

    assert storage.object_size("a/b.txt") == 11
    assert storage.object_size("a/missing.txt") is None
    copy, hasher = BytesIO(), hashlib.sha256()
    assert storage.download("a/b.txt", copy, max_bytes=11, hasher=hasher) == 11
    assert copy.getvalue() == b"hello world"
    assert hasher.hexdigest() == hashlib.sha256(b"hello world").hexdigest()
    with pytest.raises(storage.ObjectTooLargeError):
        storage.download("a/b.txt", BytesIO(), max_bytes=10)
    storage.delete(["a/b.txt", "a/missing.txt"])  # a missing key is fine
    assert storage.object_size("a/b.txt") is None


def test_ensure_bucket_creates_once_then_reuses(new_bucket_name):
    assert storage.ensure_bucket(new_bucket_name) is True
    assert storage.ensure_bucket(new_bucket_name) is False


def test_check_bucket_raises_for_a_missing_bucket(new_bucket_name):
    with pytest.raises(ClientError):
        storage.check_bucket(new_bucket_name)


def test_init_storage_command_is_safe_to_rerun(settings, new_bucket_name):
    settings.S3_MEDIA_BUCKET = new_bucket_name

    first, second = StringIO(), StringIO()
    call_command("init_storage", stdout=first)
    call_command("init_storage", stdout=second)

    assert f"Created bucket '{new_bucket_name}'" in first.getvalue()
    assert "already exists" in second.getvalue()
    origins = settings.S3_CORS_ALLOWED_ORIGINS
    assert f"Browser uploads allowed from: {', '.join(origins)}." in second.getvalue()
    rules = storage.s3_client().get_bucket_cors(Bucket=new_bucket_name)["CORSRules"]
    assert rules[0]["AllowedOrigins"] == origins


def test_presigned_upload_and_download_round_trip(media_bucket):
    """The browser/app upload path of P3-I05: PUT and GET with presigned URLs only."""
    client = storage.s3_client()
    key = "smoke/hello.txt"

    put_url = client.generate_presigned_url(
        "put_object",
        Params={"Bucket": media_bucket, "Key": key, "ContentType": "text/plain"},
        ExpiresIn=60,
    )
    upload = urllib.request.Request(
        put_url, data=b"namaskara", method="PUT", headers={"Content-Type": "text/plain"}
    )
    with urllib.request.urlopen(upload, timeout=5) as response:
        assert response.status == 200

    get_url = client.generate_presigned_url(
        "get_object", Params={"Bucket": media_bucket, "Key": key}, ExpiresIn=60
    )
    with urllib.request.urlopen(get_url, timeout=5) as response:
        assert response.read() == b"namaskara"


def test_a_download_link_can_tell_the_browser_not_to_keep_the_file(settings, media_bucket):
    """P3-I18: the links the team's phone gets (a board photo shows the owner's number) carry
    Cache-Control from the signed link itself (S3's response-cache-control), so the browser
    does not keep the picture after the screen closes. A plain link carries no such rule."""
    settings.S3_PUBLIC_ENDPOINT_URL = "http://localhost:9000"
    storage.upload("smoke/board.webp", b"a picture", content_type="image/webp")
    private = storage.presigned_download_url(
        "smoke/board.webp", expires=timedelta(minutes=1), cache_control="private, no-store"
    )
    plain = storage.presigned_download_url("smoke/board.webp", expires=timedelta(minutes=1))
    # As in the test above: the storage container, with the Host a phone on this laptop sends.
    inside = settings.S3_ENDPOINT_URL

    status, headers = send(
        private.replace("http://localhost:9000", inside, 1), Host="localhost:9000"
    )
    plain_status, plain_headers = send(
        plain.replace("http://localhost:9000", inside, 1), Host="localhost:9000"
    )
    changed = private.replace("no-store", "max-age%3D86400", 1)  # the rule is signed

    assert (status, headers["Cache-Control"]) == (200, "private, no-store")
    assert plain_status == 200
    assert "no-store" not in (plain_headers.get("Cache-Control") or "")
    assert (
        send(changed.replace("http://localhost:9000", inside, 1), Host="localhost:9000")[0] == 403
    )


def test_objects_are_private_without_a_signature(media_bucket):
    storage.s3_client().put_object(Bucket=media_bucket, Key="private.txt", Body=b"private data")

    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(f"{settings.S3_ENDPOINT_URL}/{media_bucket}/private.txt", timeout=5)

    with excinfo.value as error:  # close the error response (no leaked sockets)
        assert error.code == 403
