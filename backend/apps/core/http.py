"""A small JSON-over-HTTPS client for the message providers (D-59): the standard library only,
short timeouts, and one error type. Only https:// addresses (never a file or a plain-HTTP URL).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 10


class HttpError(Exception):
    """The provider answered with an error, or could not be reached (`status` 0)."""

    def __init__(self, status: int, answer: dict):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.answer = answer


def _json(raw: bytes) -> dict:
    try:
        value = json.loads(raw.decode("utf-8") or "{}")
    except UnicodeDecodeError, json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {"value": value}


def post_json(
    url: str, *, body: dict, headers: dict | None = None, timeout: int = TIMEOUT_SECONDS
) -> dict:
    """POST `body` as JSON; return the answer's JSON object. Raise HttpError on any failure."""
    if not url.startswith("https://"):
        raise ValueError("providers are reached over https only")
    request = urllib.request.Request(  # noqa: S310 - https only (checked above)
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            **(headers or {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return _json(response.read())
    except urllib.error.HTTPError as exc:
        raise HttpError(exc.code, _json(exc.read() or b"")) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise HttpError(0, {"error": type(exc).__name__}) from exc
