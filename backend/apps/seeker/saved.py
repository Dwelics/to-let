"""Saved homes without an account (ADR-0010 D-54).

A seeker keeps homes in their own browser: a signed cookie `tolet_saved` with up to 50 homes'
public ids, newest first. No database row and nothing personal: a public id is in the home's
own address. Signed (django.core.signing), so a changed cookie is simply ignored; HttpOnly and
SameSite=Lax, kept for a year. Saving the 51st home lets the oldest one go.

`POST /saved/<public_id>/` adds or takes out one home (CSRF-checked); `/saved/` lists them.
"""

from __future__ import annotations

import re
from datetime import timedelta

from django.http import HttpRequest, HttpResponse

from apps.core.ids import PUBLIC_ID_ALPHABET, PUBLIC_ID_LENGTH

COOKIE = "tolet_saved"
SALT = "apps.seeker.saved"
MAX_SAVED = 50
KEEP_FOR = timedelta(days=365)
SEPARATOR = "."  # a cookie-safe character that is never in a public id
PUBLIC_ID = re.compile(rf"^[{PUBLIC_ID_ALPHABET}]{{{PUBLIC_ID_LENGTH}}}$")


def saved_ids(request: HttpRequest) -> list[str]:
    """The saved homes' public ids, newest first. A missing, changed or broken cookie = none."""
    value = request.get_signed_cookie(COOKIE, default=None, salt=SALT)
    if not value:
        return []
    found: list[str] = []
    for public_id in value.split(SEPARATOR):
        if PUBLIC_ID.match(public_id) and public_id not in found:
            found.append(public_id)
    return found[:MAX_SAVED]


def toggle(ids: list[str], public_id: str, *, may_add: bool) -> tuple[list[str], bool]:
    """(the new list, whether the home is saved now). A saved home is taken out; another one is
    added first when `may_add` (a home seekers may see now), and the oldest goes past 50."""
    if public_id in ids:
        return [i for i in ids if i != public_id], False
    if not may_add or not PUBLIC_ID.match(public_id):
        return ids, False
    return [public_id, *ids][:MAX_SAVED], True


def remember(request: HttpRequest, response: HttpResponse, ids: list[str]) -> None:
    """Write the list into the visitor's cookie (or delete the cookie when it is empty)."""
    if not ids:
        response.delete_cookie(COOKIE, samesite="Lax")
        return
    response.set_signed_cookie(
        COOKIE,
        SEPARATOR.join(ids[:MAX_SAVED]),
        salt=SALT,
        max_age=int(KEEP_FOR.total_seconds()),
        secure=request.is_secure(),
        httponly=True,
        samesite="Lax",
    )
