"""The whole photo flow over real HTTP against a live test server (the "manual check" of
P3-I05, automated): start -> PUT to storage -> finish -> open the copy -> remove."""

import json
import urllib.error
import urllib.request

import pytest

from apps.accounts import tokens
from apps.media.tests import samples
from apps.media.tests.conftest import bucket_keys
from apps.media.tests.test_pipeline import put

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.integration]


def call(method: str, url: str, *, token: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read()
            return response.status, json.loads(text) if text else {}
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read() or b"{}")


def test_an_owner_uploads_a_photo_over_real_http(live_server, owner, listing, media_bucket):
    _session, issued = tokens.start_session(owner)
    api, token, data = f"{live_server.url}/api/v1", issued.access_token, samples.jpeg_bytes()
    body = {"kind": "photo", "room": "kitchen", "content_type": "image/jpeg"}

    status, started = call(
        "POST",
        f"{api}/listings/{listing.public_id}/media",
        token=token,
        body={**body, "size_bytes": len(data)},
    )
    assert status == 201, started
    media_id = started["media"]["id"]
    assert put(started["upload"]["url"], data, "image/jpeg") == 200

    status, finished = call("POST", f"{api}/media/{media_id}/finish", token=token)
    assert (status, finished["media"]["status"]) == (200, "ready")
    with urllib.request.urlopen(finished["media"]["urls"]["display"], timeout=10) as response:
        copy = response.read()
    assert copy[:4] == b"RIFF"
    assert b"GPS" not in copy

    status, _ = call("DELETE", f"{api}/media/{media_id}", token=token)
    assert status == 204
    assert bucket_keys(media_bucket) == set()  # the files went with it (after the commit)
