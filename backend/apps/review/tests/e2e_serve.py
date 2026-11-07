"""A live test server for the browser test of the review screen (scripts/e2e_review.py, P3-I11).

Not part of the normal test run: the file name doesn't match `test_*.py`, so pytest collects it
only when named on the command line, and it also needs REVIEW_E2E_SERVE=1. The browser script
starts it in a one-off container with the port published:

    docker compose run --rm -T -p 127.0.0.1:8011:8011 -e REVIEW_E2E_SERVE=1 ... web \\
        pytest apps/review/tests/e2e_serve.py -s --liveserver 0.0.0.0:8011

Everything is temporary: pytest's own test database and a fresh bucket, both removed at the
end. TEST DATA ONLY: made-up homes, owners, numbers and pictures; one Field team member who
"captured" them and one reviewer with the password the script chose.

The homes wait in this order (the oldest first), each set up for one part of the test:
  A  2 BHK, floor of a house: 4 photos, a video, the board photo, a voice note, a typed note;
     its hall photo is also on another home, its kitchen photo was taken ~1.1 km away
  B  1 BHK flat: the owner's answer is 9 days old (F5-08 -> call -> still free)
  C  3 BHK: a blurry photo (sent back, F5-04)
  D  2 BHK: nothing special (rejected, F5-05)
  E  1 BHK: another 1 BHK home 5 m away (removed, F5-11)
plus F, a home already shown to seekers that holds A's hall photo.

Talk to it on stdin, one command per line; each answer is one JSON line on stdout:
- report   what the server holds now: each home's state and reason, its checks and its
           confirmation, and the audit rows the screen wrote
- quit (or end of input) stop, and clean up
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from django.contrib.auth.models import Group
from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.utils import timezone
from PIL import ImageDraw, ImageFilter, ImageFont

from apps.accounts.models import User
from apps.core import storage
from apps.core.models import AuditLog
from apps.geo.localities import locality_for_point
from apps.listings import lifecycle
from apps.listings.models import (
    AvailabilityState,
    ConfirmationSource,
    Home,
    Lister,
    Listing,
    Locality,
    PublicationState,
)
from apps.media import pipeline
from apps.media.models import ListingMedia, MediaKind, MediaStatus
from apps.media.tests.samples import camera_exif, jpeg_bytes, make_clip, make_recording, scene
from apps.ops.roles import FIELD_TEAM, REVIEWER
from apps.privacy.models import ConsentMethod, ConsentPurpose, ConsentRecord

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(os.environ.get("REVIEW_E2E_SERVE") != "1", reason="only for e2e_review.py"),
]

# Points inside HSR Layout's sectors (OSM label points, nudged; test data).
SECTOR_2 = (12.9088805, 77.6483163)
SPOTS = {
    "A": (SECTOR_2[0] + 0.0010, SECTOR_2[1]),
    "B": (SECTOR_2[0] - 0.0010, SECTOR_2[1] + 0.0010),
    "C": (SECTOR_2[0], SECTOR_2[1] - 0.0012),
    "D": (SECTOR_2[0] + 0.0012, SECTOR_2[1] + 0.0012),
    "E": (SECTOR_2[0] - 0.0012, SECTOR_2[1] - 0.0012),
    "F": (SECTOR_2[0] + 0.0030, SECTOR_2[1] - 0.0030),
}
# TEST DATA ONLY: made-up owners' numbers (never dialled: the browser test stops the dialler).
PHONES = {key: f"+9190000000{n:02d}" for n, key in enumerate("ABCDEF", start=11)}
EVENTS = (
    "listing.start_review",
    "listing.approve",
    "listing.request_correction",
    "listing.reject",
    "listing.remove",
    "listing.mark_rented",
    "listing.confirm_availability",
    "listing.verify",
    "pii.view",
    "pii.view_refused",
    "media.view_voice",
    "media.view_board",
)


def say(**answer) -> None:
    print("E2E " + json.dumps(answer, default=str), flush=True)


def picture(label: str, seed: int, *, gps=None, blurry=False) -> bytes:
    image = scene((1600, 1200), seed=seed)
    draw = ImageDraw.Draw(image)
    draw.rectangle([60, 60, 900, 220], fill=(255, 255, 255))
    draw.text((90, 80), label, fill=(20, 20, 20), font=ImageFont.load_default(size=110))
    if blurry:
        image = image.filter(ImageFilter.GaussianBlur(18))
    return jpeg_bytes(image, exif=camera_exif(gps=gps) if gps else None)


def board_picture(number: str) -> bytes:
    image = scene((1600, 1200), seed=99)
    draw = ImageDraw.Draw(image)
    draw.rectangle([150, 250, 1450, 950], fill=(250, 250, 250), outline=(179, 38, 30), width=24)
    font = ImageFont.load_default(size=110)
    draw.text((420, 380), "TO-LET", fill=(179, 38, 30), font=font)
    draw.text((330, 620), number, fill=(20, 20, 20), font=font)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return buffer.getvalue()


def add_file(listing, by, kind, data: bytes, content_type: str, room: str = ""):
    media, _ticket = pipeline.start_upload(
        listing, by=by, kind=kind, content_type=content_type, size_bytes=len(data), room=room
    )
    storage.upload(media.original_key, data, content_type=content_type)
    media = pipeline.finish_upload(media, by=by)
    if media.status == MediaStatus.UPLOADED:  # a video: processed by the job in production
        media = pipeline.process(media)
    assert media.status == MediaStatus.READY, (kind, room, media.failure_code)
    return media


def make_home(key: str, by, *, bhk: str, home_type: str, **fields) -> Listing:
    lat, lng = SPOTS[key]
    point = Point(lng, lat, srid=4326)
    home = Home.objects.create(
        locality=locality_for_point(point) or Locality.objects.get(slug="hsr-layout"),
        home_type=home_type,
        bhk=bhk,
        location=point,
        floor_number=fields.pop("floor_number", 1),
        water_sources=fields.pop("water_sources", ["municipal"]),
        has_bike_parking=True,
        has_car_parking=False,
    )
    lister = Lister.objects.create(display_name=f"Owner {key}", phone=PHONES[key], created_by=by)
    confirmed = timezone.now() - timedelta(days=fields.pop("answer_days", 0))
    listing = Listing.objects.create(
        home=home,
        lister=lister,
        created_by=by,
        board_spotted_on=timezone.localdate(),
        availability_state=AvailabilityState.AVAILABLE_NOW,
        last_confirmed_at=confirmed,
        last_confirmed_source=ConfirmationSource.OWNER_CALL,
        **fields,
    )
    ConsentRecord.objects.create(
        lister=lister,
        listing=listing,
        purpose=ConsentPurpose.MEDIA_CAPTURE,
        method=ConsentMethod.VERBAL_PHONE,
        notice_version="copy-deck-v1",
        recorded_by=by,
    )
    return listing


def seed(team: User) -> dict[str, str]:
    """The homes, as {label: public_id}."""
    a = make_home(
        "A",
        team,
        bhk="2bhk",
        home_type="house_portion",
        rent_amount=22000,
        deposit_amount=132000,
        maintenance_amount=1500,
        notice_period_months=2,
        lock_in_months=0,
        tenant_types=["family", "bachelor_women"],
        food_preference="any",
        pets_allowed=False,
        max_occupants=4,
        viewing_keys_with="owner",
        viewing_times=["evening", "weekends"],
        # The markup must show as plain words on the review screen (the G3 gate's check).
        field_note="Water comes every 2 days. The owner's son shows the home <b>after 6 pm</b>.",
    )
    hall = picture("HALL", 1)
    far = (SPOTS["A"][0] + 0.0100, SPOTS["A"][1])  # ~1.1 km north of the pin
    add_file(a, team, MediaKind.BOARD_PHOTO, board_picture("90000 00011"), "image/jpeg")
    add_file(a, team, MediaKind.PHOTO, hall, "image/jpeg", "hall")
    bedroom = picture("BEDROOM", 2, gps=SPOTS["A"])
    add_file(a, team, MediaKind.PHOTO, bedroom, "image/jpeg", "bedroom")
    add_file(a, team, MediaKind.PHOTO, picture("KITCHEN", 3, gps=far), "image/jpeg", "kitchen")
    add_file(a, team, MediaKind.PHOTO, picture("BATHROOM", 4), "image/jpeg", "bathroom")
    with tempfile.TemporaryDirectory() as folder:
        clip = make_clip(Path(folder) / "tour.mp4", seconds=2.0, audio=False, location=None)
        add_file(a, team, MediaKind.CLIP, clip.read_bytes(), "video/mp4", "hall")
        voice = make_recording(Path(folder) / "note.webm", seconds=4.0, tags=False)
        add_file(a, team, MediaKind.VOICE_NOTE, voice.read_bytes(), "audio/webm")

    b = make_home("B", team, bhk="1bhk", home_type="apartment", rent_amount=15000, answer_days=9)
    c = make_home("C", team, bhk="3bhk", home_type="independent_house", rent_amount=38000)
    d = make_home("D", team, bhk="2bhk", home_type="house_portion", rent_amount=19000)
    e = make_home("E", team, bhk="1bhk", home_type="house_portion", rent_amount=12500)
    for n, listing in enumerate((b, c, d, e), start=10):
        add_file(listing, team, MediaKind.BOARD_PHOTO, board_picture(f"90000 000{n}"), "image/jpeg")
        for room_number, room in enumerate(("hall", "bedroom", "kitchen")):
            blurry = listing is c and room == "bedroom"
            data = picture(room.upper(), n * 10 + room_number, blurry=blurry)
            add_file(listing, team, MediaKind.PHOTO, data, "image/jpeg", room)

    # F: already shown to seekers, with A's hall photo; and E's neighbour 5 m away.
    f = make_home("F", team, bhk="3bhk", home_type="apartment", rent_amount=40000)
    add_file(f, team, MediaKind.PHOTO, hall, "image/jpeg", "hall")
    now = timezone.now()  # TEST DATA ONLY: straight to "shown", without a review
    Listing.objects.filter(pk=f.pk).update(
        publication_state=PublicationState.PUBLISHED, published_at=now, state_changed_at=now
    )
    lat, lng = SPOTS["E"]
    Home.objects.create(
        locality=e.home.locality,
        home_type="house_portion",
        bhk="1bhk",
        location=Point(lng + 0.00004, lat, srid=4326),
    )
    for listing in (a, b, c, d, e):  # sent in this order: A waits the longest
        lifecycle.submit(listing, by=team)
    homes = (a, b, c, d, e, f)
    return {key: listing.public_id for key, listing in zip("ABCDEF", homes, strict=True)}


def report(homes: dict[str, str]) -> dict:
    out = {}
    for key, public_id in homes.items():
        listing = Listing.objects.get(public_id=public_id)
        out[key] = {
            "state": listing.publication_state,
            "reason": listing.state_reason,
            "level": listing.verification_level,
            "confirmed_by": listing.last_confirmed_source,
        }
    rows = AuditLog.objects.filter(action__in=EVENTS).select_related("actor").order_by("pk")
    audit = [
        {
            "action": row.action,
            "actor": row.actor.get_username() if row.actor else None,
            "target": row.target_type,
            "changes": row.changes,
            "reason": row.reason,
            "note": row.note,
        }
        for row in rows
    ]
    text = json.dumps(audit, default=str)
    leaked = [key for key, phone in PHONES.items() if phone[-10:] in text]
    return {"homes": out, "audit": audit, "phones_in_audit": leaked, "spoken": spoken(homes)}


def spoken(homes: dict[str, str]) -> list[dict]:
    """The reviewer's spoken notes (P3-I17): whose home, by whom, ready, private, with sound."""
    from apps.capture.tests.e2e_serve import loudest_db  # the same sound check as the team's

    keys = {public_id: key for key, public_id in homes.items()}
    notes = ListingMedia.objects.filter(kind=MediaKind.REVIEW_NOTE).select_related(
        "listing", "uploaded_by"
    )
    return [
        {
            "home": keys.get(note.listing.public_id),
            "id": note.public_id,
            "by": note.uploaded_by.get_username() if note.uploaded_by else None,
            "status": note.status,
            "duration": note.duration_seconds,
            "public": ListingMedia.objects.public().filter(pk=note.pk).exists(),
            "loudest_db": loudest_db(note),
        }
        for note in notes
    ]


def test_serve_the_review_screen_for_the_browser_test(live_server, settings):
    bucket = f"tolet-e2e-{uuid.uuid4().hex[:10]}"
    storage.ensure_bucket(bucket)
    settings.S3_MEDIA_BUCKET = bucket
    # The spoken note goes from the browser straight to the bucket (P3-I17).
    storage.configure_cors([os.environ["REVIEW_E2E_ORIGIN"]], bucket=bucket)
    try:
        call_command("load_localities", verbosity=0)  # the HSR shapes (OpenStreetMap, ODbL)
        team = User.objects.create_user(
            username="e2e-priya", password=uuid.uuid4().hex, first_name="Priya", is_staff=True
        )
        team.groups.set(Group.objects.filter(name=FIELD_TEAM))
        reviewer = User.objects.create_user(
            username=os.environ["REVIEW_E2E_USER"],
            password=os.environ["REVIEW_E2E_PASSWORD"],
            first_name="Asha",
            is_staff=True,
        )
        reviewer.groups.set(Group.objects.filter(name=REVIEWER))
        homes = seed(team)
        say(ready=True, url=live_server.url, bucket=bucket, homes=homes)
        for line in sys.stdin:
            command = line.strip()
            if command == "report":
                say(report=report(homes))
            elif command == "quit":
                break
    finally:
        with contextlib.suppress(ClientError):
            client = storage.s3_client()
            for item in client.list_objects_v2(Bucket=bucket).get("Contents", []):
                client.delete_object(Bucket=bucket, Key=item["Key"])
            client.delete_bucket(Bucket=bucket)
        say(stopped=True)
