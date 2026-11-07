"""A live test server for the browser test of the team app (scripts/e2e_team_app.py, P3-I10).

Not part of the normal test run: the file name doesn't match `test_*.py`, so pytest collects it
only when named on the command line, and it also needs TEAM_E2E_SERVE=1. The browser script
starts it in a one-off container with the port published:

    docker compose run --rm -T -p 127.0.0.1:8010:8010 -e TEAM_E2E_SERVE=1 ... web \\
        pytest apps/capture/tests/e2e_serve.py -s --liveserver 0.0.0.0:8010

Everything is temporary: pytest's own test database and a fresh bucket, both removed at the
end. TEST DATA ONLY: one Field team member with the password the script chose.

Talk to it on stdin, one command per line; each answer is one JSON line on stdout:
- report                 what the server holds now (listings, permissions, photos, voice notes,
                         audit; P3-I18: the links the phone got to its own files, and the
                         files deleted)
- withdraw_photos <ref>  the owner's photo permission is withdrawn (for screen F1-23)
- send_back <ref>        a reviewer sends that home back with a typed note (P3-I16) and a
                         spoken note (P3-I17: a made-up tone, processed like a real one)
- quit (or end of input) stop, and clean up
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from django.conf import settings
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.models import User
from apps.core import storage
from apps.core.models import AuditLog
from apps.listings.models import AvailabilityEvent, Listing
from apps.media import pipeline
from apps.media.models import ListingMedia
from apps.ops.roles import FIELD_TEAM
from apps.privacy.models import ConsentPurpose, ConsentRecord

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(os.environ.get("TEAM_E2E_SERVE") != "1", reason="only for e2e_team_app.py"),
]


def say(**answer) -> None:
    print("E2E " + json.dumps(answer, default=str), flush=True)


def report() -> dict:
    listings = []
    for listing in Listing.objects.select_related("home__locality", "lister").order_by("pk"):
        home = listing.home
        listings.append(
            {
                "client_ref": str(listing.client_ref),
                "publication_state": listing.publication_state,
                "availability_state": listing.availability_state,
                "available_from": listing.available_from,
                "locality": home.locality.slug,
                "pin_set": home.location is not None,
                # TEST DATA ONLY: the browser test checks that a pin moved by hand arrived.
                "pin": [home.location.y, home.location.x] if home.location else None,
                "bhk": home.bhk,
                "home_type": home.home_type,
                "floor_number": home.floor_number,
                "water_sources": home.water_sources,
                "has_bike_parking": home.has_bike_parking,
                "has_car_parking": home.has_car_parking,
                "lister_phone_last4": listing.lister.phone[-4:] if listing.lister else None,
                "lister_role": listing.lister_role,
                "lister_name": listing.lister.display_name if listing.lister else None,
                "fields": {
                    name: getattr(listing, name)
                    for name in (
                        "listing_type",
                        "rent_amount",
                        "deposit_amount",
                        "lease_amount",
                        "lease_term_months",
                        "maintenance_amount",
                        "painting_charge_amount",
                        "notice_period_months",
                        "lock_in_months",
                        "tenant_types",
                        "food_preference",
                        "pets_allowed",
                        "max_occupants",
                        "viewing_keys_with",
                        "viewing_times",
                        "field_note",
                    )
                },
                "consents": sorted(
                    ConsentRecord.objects.active()
                    .filter(listing=listing)
                    .values_list("purpose", flat=True)
                ),
                "consent_methods": sorted(
                    set(
                        ConsentRecord.objects.filter(listing=listing).values_list(
                            "method", flat=True
                        )
                    )
                ),
                "availability_events": list(
                    AvailabilityEvent.objects.filter(listing=listing).values_list(
                        "source", "availability_state"
                    )
                ),
                "media": sorted(
                    listing.media.values_list("kind", "room", "status"),
                    key=lambda row: (row[0], row[1]),
                ),
                # P3-I18: which files exactly (a photo deleted on the phone must be gone here).
                "media_ids": list(
                    listing.media.order_by("position", "pk").values_list(
                        "kind", "room", "public_id"
                    )
                ),
                "voice_notes": [
                    voice_note(note) for note in listing.media.filter(kind="voice_note")
                ],
            }
        )
    audit = json.dumps(
        [row.changes for row in AuditLog.objects.filter(action__startswith="capture.")], default=str
    )
    # P3-I17: who listened to a reviewer's spoken note (each listen is one audit row).
    listens = list(
        AuditLog.objects.filter(action="media.view_review_note").values_list(
            "actor__username", flat=True
        )
    )
    # P3-I18: every link the phone got to a home's own files (one audit row each), and every
    # file deleted (who, which kind).
    kinds = dict(ListingMedia.objects.values_list("pk", "kind"))
    own_views = [
        [row.actor.username, kinds.get(int(row.target_id), "gone"), row.changes.get("copy")]
        for row in AuditLog.objects.filter(action="media.view_own_capture")
        .select_related("actor")
        .order_by("pk")
    ]
    removed = [
        [row.actor.username, str(row.changes.get("media", ["?"])[0]).split(":")[0]]
        for row in AuditLog.objects.filter(action="media.remove")
        .select_related("actor")
        .order_by("pk")
    ]
    return {
        "listings": listings,
        "audit_changes": audit,
        "listens": listens,
        "own_views": own_views,
        "removed": removed,
    }


def voice_note(note: ListingMedia) -> dict:
    """A voice note on the server (P3-I14): its state, length, where its files are, whether it
    is public, and a short-lived link to the copy, so the browser can play it."""
    objects = storage.s3_client().list_objects_v2(Bucket=settings.S3_MEDIA_BUCKET)
    keys = sorted(
        item["Key"] for item in objects.get("Contents", []) if note.public_id in item["Key"]
    )
    return {
        "status": note.status,
        "content_type": note.content_type,
        "duration": note.duration_seconds,
        "keys": keys,
        "public": ListingMedia.objects.public().filter(pk=note.pk).exists(),
        "url": pipeline.view_urls(note).get("voice"),
        "loudest_db": loudest_db(note),
    }


def loudest_db(note: ListingMedia) -> float | None:
    """The loudest moment of the copy, in dB (silence is about -91): proof that the phone's
    microphone recorded sound, not silence."""
    if note.status != "ready":
        return None
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "voice.m4a"
        with copy.open("wb") as file:
            storage.download(note.variant_key("voice.m4a"), file, max_bytes=50 * 1024 * 1024)
        command = [shutil.which("ffmpeg"), "-hide_banner", "-nostdin", "-i", str(copy)]
        command += ["-af", "volumedetect", "-f", "null", "-"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    match = re.search(r"max_volume: (-?[\d.]+) dB", result.stderr)
    return float(match.group(1)) if match else None


def withdraw_photos(ref: str) -> int:
    listing = Listing.objects.filter(client_ref=ref).first()
    if listing is None:
        return 0
    records = ConsentRecord.objects.active().filter(
        listing=listing, purpose=ConsentPurpose.MEDIA_CAPTURE
    )
    for record in records:
        record.withdraw(timezone.now())
    return len(records)


# The markup must reach the phone as plain words (the G3 gate's HTML-injection check).
SEND_BACK_NOTE = "Take the bedroom photo again, in daylight <b>not at night</b>."


def send_back(ref: str) -> str:
    """A reviewer (made here; TEST DATA ONLY) sends the home back to fix, with a typed note and
    a spoken one (P3-I17): a made-up tone, sent and processed the way the review screen does."""
    from apps.listings import lifecycle
    from apps.media.tests import samples
    from apps.ops.roles import REVIEWER

    reviewer, _ = User.objects.get_or_create(
        username="e2e-reviewer", defaults={"is_staff": True, "first_name": "Asha"}
    )
    reviewer.groups.set(Group.objects.filter(name=REVIEWER))
    reviewer = User.objects.get(pk=reviewer.pk)  # fresh permissions
    listing = Listing.objects.get(client_ref=ref)
    with tempfile.TemporaryDirectory() as folder:
        data = samples.make_recording(Path(folder) / "spoken.webm", seconds=3.0).read_bytes()
    spoken, _ticket = pipeline.start_upload(
        listing, by=reviewer, kind="review_note", content_type="audio/webm", size_bytes=len(data)
    )
    storage.s3_client().put_object(
        Bucket=settings.S3_MEDIA_BUCKET, Key=spoken.original_key, Body=data
    )
    spoken = pipeline.finish_upload(spoken, by=reviewer)
    if listing.publication_state == "submitted":
        lifecycle.start_review(listing, by=reviewer)
    lifecycle.request_correction(
        listing,
        by=reviewer,
        reason="media_problem",
        note=SEND_BACK_NOTE,
        voice_note=spoken.public_id,
    )
    return listing.publication_state


def test_serve_the_team_app_for_the_browser_test(live_server, settings):
    bucket = f"tolet-e2e-{uuid.uuid4().hex[:10]}"
    storage.ensure_bucket(bucket)
    settings.S3_MEDIA_BUCKET = bucket
    storage.configure_cors([os.environ["TEAM_E2E_ORIGIN"]], bucket=bucket)
    try:
        call_command("load_localities", verbosity=0)  # the HSR shapes (OpenStreetMap, ODbL)
        member = User.objects.create_user(
            username=os.environ["TEAM_E2E_USER"],
            password=os.environ["TEAM_E2E_PASSWORD"],
            first_name="Priya",
            is_staff=True,
        )
        member.groups.set(Group.objects.filter(name=FIELD_TEAM))
        say(ready=True, url=live_server.url, bucket=bucket)
        for line in sys.stdin:
            command, _, argument = line.strip().partition(" ")
            if command == "report":
                say(report=report())
            elif command == "withdraw_photos":
                say(withdrawn=withdraw_photos(argument))
            elif command == "send_back":
                say(sent_back=send_back(argument))
            elif command == "quit":
                break
    finally:
        with contextlib.suppress(ClientError):
            client = storage.s3_client()
            for item in client.list_objects_v2(Bucket=bucket).get("Contents", []):
                client.delete_object(Bucket=bucket, Key=item["Key"])
            client.delete_bucket(Bucket=bucket)
        say(stopped=True)
