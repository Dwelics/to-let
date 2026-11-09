"""A live test server for the browser test of a home's page (scripts/e2e_seeker.py, P4-I01).

Not part of the normal test run: the file name doesn't match `test_*.py`, so pytest collects it
only when named on the command line, and it also needs SEEKER_E2E_SERVE=1. The browser script
starts it in a one-off container with the port published:

    docker compose run --rm -T -p 127.0.0.1:8012:8012 -e SEEKER_E2E_SERVE=1 web \\
        pytest apps/seeker/tests/e2e_serve.py -s --liveserver 0.0.0.0:8012

Add `-e SEEKER_PREVIEW_CODES=1` to try it by hand: the login codes then go to the container's
log (`docker logs <the tolet-web-run-… container>`) instead of the browser test's memory.

Everything is temporary: pytest's own test database and a fresh bucket, both removed at the
end. TEST DATA ONLY: made-up homes, owners, numbers and pictures, processed by the real media
pipeline (WebP copies without metadata, a 720p clip without sound).

The homes, each set up for one part of the test:
  A  2 BHK rent, HSR Sector 2, everything known: 4 photos + a video, the board photo and a voice
     note (never shown), the owner said yes to calls and WhatsApp; answered 2 days ago
  B  1 BHK lease through a broker (fee known), 1 photo, many facts unknown ("Ask owner"); our
     team's visit 6 days ago (the sentence turns amber)
  C  3 BHK, a caretaker; the owner allowed no number and took back the photo permission
  D  2 BHK, the owner's answer 8 days old: not shown (the "not shown now" page)

Talk to it on stdin, one command per line; each answer is one JSON line on stdout:
- code <10 digits>       the last login code "sent" to that phone (the in-memory sender of
                         apps/seeker/tests/conftest.py; P4-I04's phone code)
- quit (or end of input) stop, and clean up
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from apps.accounts.models import User
from apps.accounts.otp import MemoryOtpSender
from apps.core import storage
from apps.geo.localities import locality_for_point
from apps.listings.models import (
    AvailabilityState,
    ConfirmationSource,
    Home,
    Lister,
    Listing,
    Locality,
    PublicationState,
)
from apps.media.models import MediaKind
from apps.media.tests.samples import jpeg_bytes, make_clip, make_recording, scene
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord
from apps.review.tests.e2e_serve import add_file, board_picture

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(os.environ.get("SEEKER_E2E_SERVE") != "1", reason="only for e2e_seeker.py"),
]

# Points inside HSR Layout's sectors (OSM label points, nudged; test data).
SECTOR_2 = (12.9088805, 77.6483163)
SPOTS = {
    "A": (SECTOR_2[0] + 0.0010, SECTOR_2[1]),
    "B": (SECTOR_2[0] - 0.0030, SECTOR_2[1] + 0.0040),
    "C": (SECTOR_2[0] + 0.0040, SECTOR_2[1] - 0.0030),
    "D": (SECTOR_2[0] - 0.0012, SECTOR_2[1] - 0.0012),
}
# TEST DATA ONLY: made-up numbers (the page must never show them).
PHONES = {key: f"+9190000001{n:02d}" for n, key in enumerate("ABCD", start=11)}


def picture(label: str, seed: int) -> bytes:
    """A made-up room photo with fine texture, so its 1600 px copy weighs about what a real
    phone photo's does (~250 KB as WebP [E]): the page's speed is measured with real weight."""
    base = scene((1600, 1200), seed=seed)
    grain = (
        Image.effect_noise((1600, 1200), 50).convert("RGB").filter(ImageFilter.GaussianBlur(0.6))
    )
    image = Image.blend(base, grain, 0.25)
    draw = ImageDraw.Draw(image)
    draw.rectangle([60, 60, 900, 220], fill=(255, 255, 255))
    draw.text((90, 80), label, fill=(20, 20, 20), font=ImageFont.load_default(size=110))
    return jpeg_bytes(image)


def say(**answer) -> None:
    print("E2E " + json.dumps(answer, default=str), flush=True)


def consent(listing: Listing, purpose: str, by: User) -> None:
    ConsentRecord.objects.create(
        lister=listing.lister,
        listing=listing,
        purpose=purpose,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="copy-deck-v1",
        recorded_by=by,
    )


def make_home(key: str, by: User, *, home: dict, answered: timedelta, **fields) -> Listing:
    lat, lng = SPOTS[key]
    point = Point(lng, lat, srid=4326)
    place = Home.objects.create(
        locality=locality_for_point(point) or Locality.objects.get(slug="hsr-layout"),
        location=point,
        address=f"House {key}, a made-up street",  # must never show
        building_name=f"Made-up Nilaya {key}",
        **home,
    )
    lister = Lister.objects.create(
        display_name=f"Owner {key} (made up)", phone=PHONES[key], created_by=by
    )
    listing = Listing.objects.create(
        home=place,
        lister=lister,
        created_by=by,
        board_spotted_on=timezone.localdate(),
        last_confirmed_at=timezone.now() - answered,
        field_note=f"Team note {key}: the owner's son shows it",  # staff only
        **fields,
    )
    consent(listing, ConsentPurpose.MEDIA_CAPTURE, by)
    return listing


def show(listing: Listing) -> None:
    now = timezone.now()  # TEST DATA ONLY: straight to "shown", without a review
    Listing.objects.filter(pk=listing.pk).update(
        publication_state=PublicationState.PUBLISHED, published_at=now, state_changed_at=now
    )


def seed(team: User) -> dict[str, str]:
    a = make_home(
        "A",
        team,
        home={
            "home_type": "house_portion",
            "bhk": "2bhk",
            "floor_number": 1,
            "water_sources": ["municipal", "borewell"],
            "water_24x7": True,
            "has_bike_parking": True,
            "has_car_parking": False,
        },
        answered=timedelta(days=2, hours=1),
        rent_amount=22000,
        deposit_amount=132000,
        maintenance_amount=1500,
        painting_charge_amount=None,
        other_charges_amount=0,
        notice_period_months=2,
        lock_in_months=0,
        furnishing="semi",
        tenant_types=["family", "bachelor_women"],
        food_preference="any",
        pets_allowed=None,
        max_occupants=4,
        viewing_keys_with="neighbour",
        viewing_times=["weekends", "evening"],
        availability_state=AvailabilityState.AVAILABLE_FROM,
        available_from=timezone.localdate() + timedelta(days=23),
        last_confirmed_source=ConfirmationSource.OWNER_CALL,
    )
    consent(a, ConsentPurpose.CONTACT_CALL, team)
    consent(a, ConsentPurpose.CONTACT_WHATSAPP, team)
    add_file(a, team, MediaKind.BOARD_PHOTO, board_picture("90000 00111"), "image/jpeg")
    for seed_no, room in enumerate(("hall", "bedroom", "kitchen", "bathroom"), start=1):
        add_file(a, team, MediaKind.PHOTO, picture(room.upper(), seed_no), "image/jpeg", room)
    with tempfile.TemporaryDirectory() as folder:
        clip = make_clip(Path(folder) / "tour.mp4", seconds=3.0, audio=False, location=None)
        add_file(a, team, MediaKind.CLIP, clip.read_bytes(), "video/mp4", "hall")
        voice = make_recording(Path(folder) / "note.webm", seconds=3.0, tags=False)
        add_file(a, team, MediaKind.VOICE_NOTE, voice.read_bytes(), "audio/webm")

    b = make_home(
        "B",
        team,
        home={"home_type": "apartment", "bhk": "1bhk", "floor_number": 0},
        answered=timedelta(days=6, hours=2),
        listing_type="lease",
        lease_amount=500000,
        lease_term_months=None,
        lister_role="broker",
        brokerage_amount=15000,
        availability_state=AvailabilityState.AVAILABLE_NOW,
        last_confirmed_source=ConfirmationSource.FIELD_VISIT,
    )
    consent(b, ConsentPurpose.CONTACT_CALL, team)
    add_file(b, team, MediaKind.PHOTO, picture("HALL", 11), "image/jpeg", "hall")

    c = make_home(
        "C",
        team,
        home={"home_type": "independent_house", "bhk": "3bhk", "has_car_parking": True},
        answered=timedelta(hours=3),
        rent_amount=38000,
        deposit_amount=380000,
        lister_role="caretaker",
        availability_state=AvailabilityState.AVAILABLE_NOW,
        last_confirmed_source=ConfirmationSource.OPS_CALL,
    )
    add_file(c, team, MediaKind.PHOTO, picture("HALL", 21), "image/jpeg", "hall")
    ConsentRecord.objects.filter(listing=c).update(withdrawn_at=timezone.now())

    d = make_home(
        "D",
        team,
        home={"home_type": "house_portion", "bhk": "2bhk"},
        answered=timedelta(days=8),
        rent_amount=19000,
        availability_state=AvailabilityState.AVAILABLE_NOW,
        last_confirmed_source=ConfirmationSource.OWNER_CALL,
    )
    for listing in (a, b, c, d):
        show(listing)
    return {key: x.public_id for key, x in zip("ABCD", (a, b, c, d), strict=True)}


def private_values(homes: dict[str, str]) -> list[str]:
    """What no page may contain: the numbers, names, addresses, notes, pins, private files."""
    values = [phone[-10:] for phone in PHONES.values()]
    values += [f"{phone[-10:-5]} {phone[-5:]}" for phone in PHONES.values()]  # "90000 00111"
    for listing in Listing.objects.filter(public_id__in=homes.values()).select_related(
        "home", "lister"
    ):
        values += [
            listing.lister.display_name,
            listing.home.address,
            listing.home.building_name,
            listing.field_note,
            f"{listing.home.location.y:.5f}",
            f"{listing.home.location.x:.5f}",
        ]
        values += [
            m.public_id
            for m in listing.media.filter(kind__in=(MediaKind.BOARD_PHOTO, MediaKind.VOICE_NOTE))
        ]
    return [*values, "private/"]


def test_serve_a_homes_page_for_the_browser_test(live_server, settings):
    bucket = f"tolet-e2e-{uuid.uuid4().hex[:10]}"
    storage.ensure_bucket(bucket)
    settings.S3_MEDIA_BUCKET = bucket
    if os.environ.get("SEEKER_PREVIEW_CODES") == "1":
        # A person trying the preview by hand: the login codes go to this container's log
        # ("DEV ONLY - login code …"), as on the dev server. The browser test reads them from
        # memory instead (the `code` command).
        settings.OTP_SENDER_BACKEND = "apps.accounts.otp.ConsoleOtpSender"
    try:
        call_command("load_localities", verbosity=0)  # the HSR shapes (OpenStreetMap, ODbL)
        team = User.objects.create_user(
            username="e2e-priya", password=uuid.uuid4().hex, first_name="Priya", is_staff=True
        )
        homes = seed(team)
        names = {
            key: Listing.objects.get(public_id=public_id).lister.display_name
            for key, public_id in homes.items()
        }
        say(
            ready=True,
            url=live_server.url,
            homes=homes,
            private=private_values(homes),
            numbers=PHONES,  # what F2-08 shows after the right code (and no page before it)
            names=names,
        )
        for line in sys.stdin:
            command, _, rest = line.strip().partition(" ")
            if command == "quit":
                break
            if command == "code":
                sent = [c.code for c in MemoryOtpSender.outbox if c.phone.endswith(rest)]
                say(code=sent[-1] if sent else None)
    finally:
        with contextlib.suppress(ClientError):
            client = storage.s3_client()
            for item in client.list_objects_v2(Bucket=bucket).get("Contents", []):
                client.delete_object(Bucket=bucket, Key=item["Key"])
            client.delete_bucket(Bucket=bucket)
        say(stopped=True)
