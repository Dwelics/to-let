"""Helpers for the posting tests (ADR-0011). TEST DATA ONLY: made-up people, homes and photo
rows without files."""

from __future__ import annotations

import itertools
import random

from django.contrib.gis.geos import MultiPolygon, Polygon
from django.test import Client

from apps.accounts.models import User
from apps.listings.models import Bhk, HomeType, ListingType, Locality
from apps.listings.tests.factories import make_locality
from apps.media.models import ListingMedia, MediaKind
from apps.media.tests.factories import make_media
from apps.posting import service
from apps.posting.models import Post, Relation

_numbers = itertools.count(1)
_random = random.Random(20261204)

# Inside the test area: HSR Layout, Bengaluru (longitude 77.63-77.65, latitude 12.90-12.92).
LAT, LNG = 12.9116, 77.6387
OWNER_PHONE = "9612345678"  # the owner of a shared home (made up)
OWNER_DIGITS = "91" + OWNER_PHONE  # as WhatsApp gives the sender


def make_area(**fields) -> Locality:
    box = Polygon.from_bbox((77.63, 12.90, 77.65, 12.92))
    values = {
        "name": "HSR Sector 2",
        "slug": "hsr-sector-2",
        "boundary": MultiPolygon(box, srid=4326),
    }
    values.update(fields)
    return make_locality(**values)


def person(phone: str = "") -> User:
    n = next(_numbers)
    return User.objects.create_user(username=f"u-poster-{n}", phone=phone or f"97{n:08d}")


def signed_in(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def basics(relation: str = Relation.OWNER, **fields) -> service.Basics:
    values: dict = {
        "relation": relation,
        "home_type": HomeType.APARTMENT,
        "bhk": Bhk.BHK2,
        "listing_type": ListingType.RENT,
        "amount": 18000,
        "deposit": 50000,
        "lat": LAT,
        "lng": LNG,
    }
    values.update(fields)
    return service.Basics(**values)


def fingerprints() -> dict:
    """A picture's own fingerprints, far from every other's (no false "photo elsewhere")."""
    return {"phash": _random.getrandbits(62), "sha256": f"{_random.getrandbits(256):064x}"}


def add_photos(post: Post, count: int = 3, **fields) -> list[ListingMedia]:
    """Ready photos the poster uploaded (rows only, no files)."""
    return [
        make_media(post.listing, uploaded_by=post.poster, **{**fingerprints(), **fields})
        for _ in range(count)
    ]


def add_board(post: Post) -> ListingMedia:
    return make_media(
        post.listing, kind=MediaKind.BOARD_PHOTO, uploaded_by=post.poster, **fingerprints()
    )


def owner_post(user: User | None = None, **fields) -> Post:
    """An owner's own post, complete: ready for Send."""
    post = service.start(user or person(), basics(Relation.OWNER, **fields))
    add_photos(post)
    return post


def shared_post(
    relation: str = Relation.TENANT,
    *,
    user: User | None = None,
    owner_phone: str = OWNER_PHONE,
    **fields,
) -> Post:
    """A tenant's or neighbour's post with the owner's number: ready for Send."""
    post = service.start(user or person(), basics(relation, **fields))
    add_photos(post)
    if relation == Relation.NEIGHBOUR:
        add_board(post)
    service.set_owner_number(post, owner_phone)
    return post


def sent_shared(relation: str = Relation.TENANT, **kwargs) -> Post:
    """A shared post, sent: waiting for the owner's yes."""
    post = shared_post(relation, **kwargs)
    service.send(post)
    post.refresh_from_db()
    return post
