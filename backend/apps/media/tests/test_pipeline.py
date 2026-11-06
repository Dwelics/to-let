"""The media pipeline against the real storage container (P3-I05 acceptance):
presigned uploads, fingerprints stored, EXIF GPS stripped from public copies (kept encrypted),
a clip transcoded with ffmpeg, retries, removal and clean-up."""

import hashlib
import io
import urllib.error
import urllib.request
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from apps.core import audit, storage
from apps.listings.models import PublicationState
from apps.listings.tests.factories import HSR_POINT, make_listing, make_listing_in
from apps.media import hashing, images, pipeline, rules
from apps.media.errors import MediaError
from apps.media.models import TEAM_KINDS, FailureCode, ListingMedia, MediaKind, MediaStatus, Room
from apps.media.tests import samples
from apps.media.tests.conftest import bucket_keys
from apps.media.tests.factories import make_media
from apps.media.tests.test_images import PIXEL_CHUNKS, webp_chunks
from apps.media.tests.test_video import ffprobe

pytestmark = [pytest.mark.django_db, pytest.mark.integration]


def put(url: str, data: bytes, content_type: str, **headers) -> int:
    """What the phone does with the upload URL. Returns the HTTP status."""
    request = urllib.request.Request(
        url, data=data, method="PUT", headers={"Content-Type": content_type, **headers}
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status
    except urllib.error.HTTPError as error:
        with error:
            return error.code


def read_object(key: str) -> bytes:
    buffer = io.BytesIO()
    storage.download(key, buffer, max_bytes=500 * rules.MIB)
    return buffer.getvalue()


def upload(listing, by, data, *, kind=MediaKind.PHOTO, content_type="image/jpeg", finish=True):
    room = "" if kind in TEAM_KINDS else Room.HALL
    media, ticket = pipeline.start_upload(
        listing, by=by, kind=kind, content_type=content_type, size_bytes=len(data), room=room
    )
    assert put(ticket.url, data, content_type) == 200
    return pipeline.finish_upload(media, by=by) if finish else media


def refused(code: str, action, *args, **kwargs) -> MediaError:
    with pytest.raises(MediaError) as error:
        action(*args, **kwargs)
    assert error.value.code == code, error.value.message
    return error.value


# --- Starting an upload: who, what, how big ---------------------------------------------------


class TestStartUpload:
    def start(self, listing, by, **overrides):
        values = {
            "kind": MediaKind.PHOTO,
            "content_type": "image/jpeg",
            "size_bytes": 1000,
            "room": Room.HALL,
        }
        values.update(overrides)
        return pipeline.start_upload(listing, by=by, **values)

    def test_staff_get_a_signed_upload_url(self, listing, staff, media_bucket):
        media, ticket = self.start(listing, staff, room=Room.BEDROOM, room_number=2)

        assert media.status == MediaStatus.AWAITING_UPLOAD
        assert (media.room, media.room_number, media.uploaded_by) == (Room.BEDROOM, 2, staff)
        assert ticket.method == "PUT"
        assert ticket.headers == {"Content-Type": "image/jpeg"}
        assert ticket.expires_in == 15 * 60
        assert media.original_key in ticket.url
        assert "X-Amz-Signature=" in ticket.url

    def test_the_owner_may_upload_without_a_separate_consent(self, owner, media_bucket):
        listing = make_listing()
        listing.lister.user = owner
        listing.lister.save(update_fields=["user"])

        media, _ticket = self.start(listing, owner)

        assert media.uploaded_by == owner

    def test_staff_need_the_owners_media_consent(self, staff, media_bucket):
        listing = make_listing()  # no consent recorded

        refused("media_consent_missing", self.start, listing, staff)
        # The board is a public sign: its photo needs no consent.
        media, _ticket = self.start(listing, staff, kind=MediaKind.BOARD_PHOTO, room="")
        assert media.kind == MediaKind.BOARD_PHOTO

    def test_a_withdrawn_consent_does_not_count(self, listing, staff, media_bucket):
        listing.consents.get().withdraw()

        refused("media_consent_missing", self.start, listing, staff)

    @pytest.mark.parametrize("who", ["seeker", "inactive staff", "nobody"])
    def test_others_may_not_upload(self, listing, user, who):
        by = {
            "seeker": user(),
            "inactive staff": user(is_staff=True, is_active=False),
            "nobody": None,
        }[who]

        error = refused("not_allowed", self.start, listing, by)

        assert error.status == 403

    def test_only_staff_add_the_board_photo(self, listing, owner):
        refused("not_allowed", self.start, listing, owner, kind=MediaKind.BOARD_PHOTO, room="")

    @pytest.mark.parametrize(
        "state",
        [PublicationState.REJECTED, PublicationState.CLOSED_RENTED, PublicationState.REMOVED],
    )
    def test_closed_listings_take_no_uploads(self, staff, state):
        listing = make_listing_in(state, media=False)

        refused("listing_closed", self.start, listing, staff)

    @pytest.mark.parametrize(
        ("overrides", "code"),
        [
            ({"content_type": "image/gif"}, "unsupported_format"),
            ({"kind": MediaKind.CLIP, "content_type": "image/jpeg"}, "unsupported_format"),
            ({"size_bytes": rules.MAX_PHOTO_BYTES + 1}, "too_large"),
            ({"kind": MediaKind.CLIP, "content_type": "video/mp4", "size_bytes": 0}, "empty_file"),
            ({"room": ""}, "bad_room"),
            ({"kind": MediaKind.BOARD_PHOTO, "room": Room.HALL}, "bad_room"),
            ({"kind": "selfie"}, "bad_kind"),
        ],
    )
    def test_wrong_files_are_refused_at_once(self, listing, staff, overrides, code):
        refused(code, self.start, listing, staff, **overrides)

        assert not listing.media.exists()

    def test_a_listing_has_a_media_limit(self, listing, staff, monkeypatch, media_bucket):
        monkeypatch.setattr(rules, "MAX_MEDIA_PER_LISTING", 2)
        self.start(listing, staff)
        self.start(listing, staff)

        refused("too_many_media", self.start, listing, staff)

    def test_new_items_go_to_the_end(self, listing, staff, media_bucket):
        positions = [self.start(listing, staff)[0].position for _ in range(3)]

        assert positions == [0, 1, 2]


# --- Photos ------------------------------------------------------------------------------------


class TestPhotos:
    def test_a_photo_is_fingerprinted_scored_and_copied_without_metadata(
        self, listing, staff, media_bucket, tmp_path
    ):
        data = samples.jpeg_bytes()

        media = upload(listing, staff, data)

        assert media.status == MediaStatus.READY, media.failure_code
        # Hashes stored (acceptance).
        assert media.sha256 == hashlib.sha256(data).hexdigest()
        (tmp_path / "same.jpg").write_bytes(data)
        expected = images.analyse(images.open_photo(tmp_path / "same.jpg").image)
        assert media.phash == hashing.to_signed(expected.phash)
        assert (media.blur_score, media.brightness) == (expected.blur_score, expected.brightness)
        assert media.quality_flags == []
        assert (media.width, media.height) == (1200, 900)
        assert media.captured_at is not None
        assert media.capture_point == pytest.approx(samples.HSR_GPS, abs=1e-6)
        # Public copies exist and have NO EXIF at all, so no GPS (acceptance).
        prefix = f"public/media/{media.public_id}/"
        assert {f"{prefix}thumb.webp", f"{prefix}display.webp"} <= bucket_keys(media_bucket)
        for name in ("thumb.webp", "display.webp"):
            copy = read_object(media.variant_key(name))
            assert set(webp_chunks(copy)) <= PIXEL_CHUNKS
            assert b"GPS" not in copy
            assert b"TestCam" not in copy
            assert samples.SECRET_COMMENT not in copy

    def test_the_gps_point_is_encrypted_in_the_database(self, listing, staff, media_bucket):
        media = upload(listing, staff, samples.jpeg_bytes())

        with connection.cursor() as cursor:
            cursor.execute("SELECT capture_gps FROM media_listingmedia WHERE id = %s", [media.pk])
            (raw,) = cursor.fetchone()

        assert raw.startswith("gAAAA")  # a Fernet token
        assert "12.91" not in raw
        assert "77.63" not in raw

    def test_the_original_is_private(self, listing, staff, media_bucket, settings):
        media = upload(listing, staff, samples.jpeg_bytes())

        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(  # no signature
                f"{settings.S3_ENDPOINT_URL}/{media_bucket}/{media.original_key}", timeout=5
            )

        with error.value as response:
            assert response.code == 403

    def test_view_links_open_the_copies(self, listing, staff, media_bucket):
        media = upload(listing, staff, samples.jpeg_bytes())

        urls = pipeline.view_urls(media)

        assert set(urls) == {"thumb", "display"}
        with urllib.request.urlopen(urls["thumb"], timeout=5) as response:
            assert response.headers["Content-Type"] == "image/webp"
            assert response.read()[:4] == b"RIFF"

    def test_the_board_photo_stays_private(self, listing, staff, media_bucket):
        board = upload(listing, staff, samples.jpeg_bytes(), kind=MediaKind.BOARD_PHOTO)
        photo = upload(listing, staff, samples.jpeg_bytes(samples.scene(seed=9)))

        assert board.status == MediaStatus.READY
        assert board.variant_key("thumb.webp").startswith("private/derived/")
        assert list(ListingMedia.objects.public()) == [photo]

    def test_a_dark_blurry_photo_is_flagged_not_refused(self, listing, staff, media_bucket):
        gloomy = samples.blurred(samples.scene(), 8).point(lambda value: value // 6)

        media = upload(listing, staff, samples.jpeg_bytes(gloomy))

        assert media.status == MediaStatus.READY
        assert {"blurry", "too_dark"} <= set(media.quality_flags)

    def test_a_file_that_is_not_a_picture_fails(self, listing, staff, media_bucket):
        media = upload(listing, staff, b"this is not a jpeg at all")

        assert (media.status, media.failure_code) == (
            MediaStatus.FAILED,
            FailureCode.UNSUPPORTED_FORMAT,
        )


# --- Finishing an upload ------------------------------------------------------------------------


class TestFinish:
    def test_finishing_before_the_upload_is_refused(self, listing, staff, media_bucket):
        media, _ticket = pipeline.start_upload(
            listing, by=staff, kind=MediaKind.PHOTO, content_type="image/jpeg", size_bytes=10,
            room=Room.HALL,
        )  # fmt: skip

        refused("upload_missing", pipeline.finish_upload, media, by=staff)

        assert ListingMedia.objects.get(pk=media.pk).status == MediaStatus.AWAITING_UPLOAD

    def test_finishing_twice_is_safe(self, listing, staff, media_bucket):
        media = upload(listing, staff, samples.jpeg_bytes())

        again = pipeline.finish_upload(media, by=staff)

        assert again.status == MediaStatus.READY
        assert again.attempts == 1

    def test_only_the_uploader_side_may_finish(self, listing, staff, user, media_bucket):
        media = upload(listing, staff, samples.jpeg_bytes(), finish=False)

        refused("not_allowed", pipeline.finish_upload, media, by=user())

    def test_the_signed_url_takes_only_the_announced_file(self, listing, staff, media_bucket):
        data = samples.jpeg_bytes()
        _media, ticket = pipeline.start_upload(
            listing, by=staff, kind=MediaKind.PHOTO, content_type="image/jpeg",
            size_bytes=len(data), room=Room.HALL,
        )  # fmt: skip

        assert put(ticket.url, data, "image/png") == 403  # another type
        assert put(ticket.url, data + b"more", "image/jpeg") == 403  # another size
        assert put(ticket.url, data, "image/jpeg") == 200

    def test_a_file_of_another_size_fails_and_is_deleted(
        self, listing, staff, media_bucket, django_capture_on_commit_callbacks
    ):
        media, _ticket = pipeline.start_upload(
            listing, by=staff, kind=MediaKind.PHOTO, content_type="image/jpeg", size_bytes=100,
            room=Room.HALL,
        )  # fmt: skip
        # Straight into storage, around the signed URL (as a broken client might).
        storage.upload(media.original_key, b"x" * 150, content_type="image/jpeg")

        with django_capture_on_commit_callbacks(execute=True):
            media = pipeline.finish_upload(media, by=staff)

        assert (media.status, media.failure_code) == (MediaStatus.FAILED, FailureCode.SIZE_MISMATCH)
        assert media.original_key not in bucket_keys(media_bucket)


# --- Clips ---------------------------------------------------------------------------------------


class TestClips:
    def test_a_clip_is_transcoded_to_720p_without_audio_or_location(
        self, listing, staff, media_bucket, tmp_path
    ):
        data = samples.make_clip(tmp_path / "room.mp4", size="1080x1920").read_bytes()

        media = upload(listing, staff, data, kind=MediaKind.CLIP, content_type="video/mp4")
        assert media.status == MediaStatus.UPLOADED  # clips wait for process_media

        assert pipeline.process_pending() == {MediaStatus.READY: 1}

        media.refresh_from_db()
        assert media.sha256 == hashlib.sha256(data).hexdigest()
        assert media.phash is not None
        assert media.duration_seconds == pytest.approx(2.0, abs=0.1)
        assert (media.width, media.height) == (1080, 1920)
        assert media.capture_point == pytest.approx(samples.HSR_GPS, abs=1e-6)
        assert media.captured_at is not None
        copy = tmp_path / "copy.mp4"
        copy.write_bytes(read_object(media.variant_key("clip.mp4")))
        info = ffprobe(copy)
        kinds = [stream["codec_type"] for stream in info["streams"]]
        assert kinds == ["video"]  # no audio
        (picture,) = info["streams"]
        assert (picture["codec_name"], picture["width"], picture["height"]) == ("h264", 720, 1280)
        assert "location" not in info["format"].get("tags", {})
        assert samples.HSR_ISO6709.encode() not in copy.read_bytes()
        thumb = read_object(media.variant_key("thumb.webp"))
        assert set(webp_chunks(thumb)) <= PIXEL_CHUNKS

    def test_a_webm_clip_works_too(self, listing, staff, media_bucket, tmp_path):
        data = samples.make_clip(tmp_path / "web.webm", container="webm", seconds=1.5).read_bytes()

        upload(listing, staff, data, kind=MediaKind.CLIP, content_type="video/webm")

        assert pipeline.process_pending() == {MediaStatus.READY: 1}

    def test_a_too_long_clip_fails(self, listing, staff, media_bucket, tmp_path, monkeypatch):
        monkeypatch.setattr(rules, "MAX_CLIP_SECONDS", 1)
        data = samples.make_clip(tmp_path / "long.mp4", seconds=3).read_bytes()
        media = upload(listing, staff, data, kind=MediaKind.CLIP, content_type="video/mp4")

        media = pipeline.process(media)

        assert (media.status, media.failure_code) == (MediaStatus.FAILED, FailureCode.TOO_LONG)

    def test_a_playlist_posing_as_a_clip_is_refused(self, listing, staff, media_bucket):
        playlist = b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:10.0,\nfile:///etc/passwd\n"
        media = upload(listing, staff, playlist, kind=MediaKind.CLIP, content_type="video/mp4")

        media = pipeline.process(media)

        assert (media.status, media.failure_code) == (
            MediaStatus.FAILED,
            FailureCode.UNSUPPORTED_FORMAT,
        )


# --- Voice notes (P3-I14) ------------------------------------------------------------------------


def record(listing, by, tmp_path, *, container="webm", content_type="audio/webm", **kw):
    """A voice note recorded on the phone and sent like a photo."""
    data = samples.make_recording(tmp_path / f"note.{container}", container=container, **kw)
    return upload(
        listing, by, data.read_bytes(), kind=MediaKind.VOICE_NOTE, content_type=content_type
    )


class TestVoiceNotes:
    def test_a_voice_note_is_kept_private_with_a_copy_every_browser_plays(
        self, staff, media_bucket, tmp_path
    ):
        listing = make_listing()  # no media consent: a voice note is our teammate's own words
        data = samples.make_recording(tmp_path / "note.webm").read_bytes()

        media = upload(listing, staff, data, kind=MediaKind.VOICE_NOTE, content_type="audio/webm")

        assert media.status == MediaStatus.READY, media.failure_code  # processed at once
        assert media.sha256 == hashlib.sha256(data).hexdigest()
        assert media.duration_seconds == pytest.approx(3.0, abs=0.1)  # Chrome's WebM had none
        assert (media.room, media.phash, media.width, media.capture_gps) == ("", None, None, None)
        assert bucket_keys(media_bucket) == {
            f"private/originals/{media.public_id}",
            f"private/derived/{media.public_id}/voice.m4a",
        }
        copy = tmp_path / "voice.m4a"
        copy.write_bytes(read_object(media.variant_key("voice.m4a")))
        info = ffprobe(copy)
        assert [(s["codec_type"], s["codec_name"]) for s in info["streams"]] == [("audio", "aac")]
        assert "comment" not in info["format"].get("tags", {})
        assert samples.SECRET_COMMENT not in copy.read_bytes()
        assert list(ListingMedia.objects.public()) == []  # never public
        urls = pipeline.view_urls(media)
        assert set(urls) == {"voice"}
        with urllib.request.urlopen(urls["voice"], timeout=5) as response:
            assert response.headers["Content-Type"] == "audio/mp4"

    @pytest.mark.parametrize(
        ("container", "content_type"), [("ogg", "audio/ogg"), ("mp4", "audio/mp4")]
    )
    def test_firefox_and_safari_recordings_work_too(
        self, listing, staff, media_bucket, tmp_path, container, content_type
    ):
        media = record(listing, staff, tmp_path, container=container, content_type=content_type)

        assert media.status == MediaStatus.READY, media.failure_code
        assert media.duration_seconds == pytest.approx(3.0, abs=0.1)

    @pytest.mark.parametrize("who", ["owner", "seeker"])
    def test_only_our_team_adds_voice_notes(self, listing, owner, user, who):
        by = owner if who == "owner" else user()

        refused(
            "not_allowed",
            pipeline.start_upload,
            listing,
            by=by,
            kind=MediaKind.VOICE_NOTE,
            content_type="audio/webm",
            size_bytes=1000,
        )

    @pytest.mark.parametrize(
        ("overrides", "code"),
        [
            ({"content_type": "audio/mpeg"}, "unsupported_format"),
            ({"content_type": "audio/webm;codecs=opus"}, "unsupported_format"),  # the bare type
            ({"content_type": "image/jpeg"}, "unsupported_format"),
            ({"size_bytes": rules.MAX_VOICE_BYTES + 1}, "too_large"),
            ({"room": Room.HALL}, "bad_room"),
            ({"room_number": 2}, "bad_room"),
        ],
    )
    def test_wrong_voice_notes_are_refused_at_once(self, listing, staff, overrides, code):
        values = {"kind": MediaKind.VOICE_NOTE, "content_type": "audio/webm", "size_bytes": 1000}

        refused(code, pipeline.start_upload, listing, by=staff, **{**values, **overrides})

        assert not listing.media.exists()

    def test_a_voice_note_may_be_as_big_as_its_own_limit(self, listing, staff, media_bucket):
        media, _ticket = pipeline.start_upload(
            listing, by=staff, kind=MediaKind.VOICE_NOTE, content_type="audio/webm",
            size_bytes=rules.MAX_VOICE_BYTES,
        )  # fmt: skip

        assert media.max_bytes == rules.MAX_VOICE_BYTES < rules.MAX_PHOTO_BYTES

    def test_a_too_long_voice_note_fails(self, listing, staff, media_bucket, tmp_path, monkeypatch):
        monkeypatch.setattr(rules, "MAX_VOICE_SECONDS", 1)

        media = record(
            listing, staff, tmp_path, container="ogg", content_type="audio/ogg", seconds=4
        )

        assert (media.status, media.failure_code) == (MediaStatus.FAILED, FailureCode.TOO_LONG)
        assert f"private/derived/{media.public_id}/voice.m4a" not in bucket_keys(media_bucket)

    def test_a_long_chrome_note_without_a_length_fails_on_its_copy(
        self, listing, staff, media_bucket, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(rules, "MAX_VOICE_SECONDS", 1)  # the copy is cut at 3 s > 2.5 s

        media = record(listing, staff, tmp_path, seconds=5)  # WebM: no length to read first

        assert (media.status, media.failure_code) == (MediaStatus.FAILED, FailureCode.TOO_LONG)

    def test_a_tap_is_not_a_voice_note(self, listing, staff, media_bucket, tmp_path):
        media = record(
            listing, staff, tmp_path, container="ogg", content_type="audio/ogg", seconds=0.4
        )

        assert (media.status, media.failure_code) == (MediaStatus.FAILED, FailureCode.TOO_SHORT)

    def test_a_file_without_sound_fails(self, listing, staff, media_bucket, tmp_path):
        film = samples.make_clip(tmp_path / "film.mp4", seconds=1, audio=False).read_bytes()

        media = upload(listing, staff, film, kind=MediaKind.VOICE_NOTE, content_type="audio/mp4")

        assert (media.status, media.failure_code) == (MediaStatus.FAILED, FailureCode.NO_AUDIO)

    def test_a_picture_posing_as_a_voice_note_fails(self, listing, staff, media_bucket):
        data = samples.jpeg_bytes()

        media = upload(listing, staff, data, kind=MediaKind.VOICE_NOTE, content_type="audio/webm")

        assert (media.status, media.failure_code) == (
            MediaStatus.FAILED,
            FailureCode.UNSUPPORTED_FORMAT,
        )

    def test_the_owner_may_not_finish_or_remove_a_voice_note(
        self, listing, staff, owner, media_bucket, tmp_path, django_capture_on_commit_callbacks
    ):
        data = samples.make_recording(tmp_path / "note.webm").read_bytes()
        started = upload(
            listing, staff, data, kind=MediaKind.VOICE_NOTE, content_type="audio/webm",
            finish=False,
        )  # fmt: skip

        refused("not_allowed", pipeline.finish_upload, started, by=owner)
        ready = pipeline.finish_upload(started, by=staff)
        refused("not_allowed", pipeline.remove, ready, by=owner)
        with django_capture_on_commit_callbacks(execute=True):
            pipeline.remove(ready, by=staff)

        assert not listing.media.exists()
        assert bucket_keys(media_bucket) == set()  # the original and the copy

    def test_the_owners_screens_never_list_voice_notes(self, listing, staff, owner):
        photo = make_media(listing)
        note = make_media(listing, kind=MediaKind.VOICE_NOTE)

        assert list(pipeline.media_for(listing, owner)) == [photo]
        assert list(pipeline.media_for(listing, staff)) == [photo, note]

    def test_the_command_also_cleans_up_failed_voice_notes(self, listing, media_bucket):
        old = timezone.now() - rules.ABANDONED_AFTER - timedelta(minutes=1)
        failed = make_media(
            listing, kind=MediaKind.VOICE_NOTE, status=MediaStatus.FAILED,
            failure_code=FailureCode.NO_AUDIO,
        )  # fmt: skip
        ListingMedia.objects.filter(pk=failed.pk).update(updated_at=old)
        storage.upload(failed.original_key, b"not a sound", content_type="audio/webm")

        assert pipeline.purge_abandoned() == 1

        assert bucket_keys(media_bucket) == set()


# --- Retries --------------------------------------------------------------------------------------


class TestRetries:
    def test_an_unexpected_error_is_retried_then_fails(
        self, listing, staff, media_bucket, monkeypatch
    ):
        def broken(path):
            raise RuntimeError("a bug")

        monkeypatch.setattr(images, "open_photo", broken)

        media = upload(listing, staff, samples.jpeg_bytes())
        assert (media.status, media.attempts) == (MediaStatus.UPLOADED, 1)
        media = pipeline.process(media)
        assert (media.status, media.attempts) == (MediaStatus.UPLOADED, 2)
        media = pipeline.process(media)

        assert (media.status, media.failure_code) == (
            MediaStatus.FAILED,
            FailureCode.PROCESSING_ERROR,
        )
        assert media.attempts == rules.MAX_PROCESSING_ATTEMPTS

    def test_an_item_a_crashed_worker_left_is_taken_again(self, listing, staff, media_bucket):
        media = upload(listing, staff, samples.jpeg_bytes(), finish=False)
        ListingMedia.objects.filter(pk=media.pk).update(
            status=MediaStatus.PROCESSING,
            processing_started_at=timezone.now() - rules.STUCK_PROCESSING_AFTER - timedelta(1),
        )

        assert pipeline.process_pending() == {MediaStatus.READY: 1}

    def test_an_item_being_processed_now_is_left_alone(self, listing, staff, media_bucket):
        media = upload(listing, staff, samples.jpeg_bytes(), finish=False)
        ListingMedia.objects.filter(pk=media.pk).update(
            status=MediaStatus.PROCESSING, processing_started_at=timezone.now()
        )

        assert pipeline.process(media).status == MediaStatus.PROCESSING
        assert pipeline.process_pending() == {}

    def test_an_item_removed_while_processing_leaves_no_files(
        self, listing, staff, media_bucket, monkeypatch, django_capture_on_commit_callbacks
    ):
        real = pipeline._process_photo

        def remove_meanwhile(media):
            results = real(media)
            ListingMedia.objects.filter(pk=media.pk).delete()  # the owner deleted it
            return results

        monkeypatch.setattr(pipeline, "_process_photo", remove_meanwhile)
        media = upload(listing, staff, samples.jpeg_bytes(), finish=False)

        with django_capture_on_commit_callbacks(execute=True):
            refused("not_found", pipeline.finish_upload, media, by=staff)

        assert bucket_keys(media_bucket) == set()


# --- Remove, clean-up, signals ---------------------------------------------------------------


class TestRemoveAndCleanUp:
    def test_removing_deletes_the_files_and_is_audited(
        self, listing, staff, media_bucket, django_capture_on_commit_callbacks
    ):
        media = upload(listing, staff, samples.jpeg_bytes())

        with django_capture_on_commit_callbacks(execute=True):
            pipeline.remove(media, by=staff)

        assert not ListingMedia.objects.filter(pk=media.pk).exists()
        assert bucket_keys(media_bucket) == set()
        (row,) = audit.history_for(listing).filter(action="media.remove")
        assert row.actor == staff
        assert row.changes["media"] == [f"photo:hall:{media.public_id}", None]

    def test_the_owner_may_remove_photos_but_not_the_board(self, listing, owner, staff):
        photo = make_media(listing)
        board = make_media(listing, kind=MediaKind.BOARD_PHOTO)

        refused("not_allowed", pipeline.remove, board, by=owner)
        pipeline.remove(photo, by=owner)

        assert list(listing.media.all()) == [board]

    def test_abandoned_and_failed_uploads_are_deleted_after_a_day(self, listing, media_bucket):
        old = timezone.now() - rules.ABANDONED_AFTER - timedelta(minutes=1)
        never_finished = make_media(listing, status=MediaStatus.AWAITING_UPLOAD)
        failed = make_media(listing, status=MediaStatus.FAILED, failure_code=FailureCode.CORRUPT)
        recent = make_media(listing, status=MediaStatus.AWAITING_UPLOAD)
        ready = make_media(listing)
        ListingMedia.objects.filter(pk__in=[never_finished.pk, failed.pk, ready.pk]).update(
            created_at=old, updated_at=old
        )
        storage.upload(never_finished.original_key, b"half a photo", content_type="image/jpeg")

        assert pipeline.purge_abandoned() == 2

        assert set(listing.media.all()) == {recent, ready}
        assert bucket_keys(media_bucket) == set()

    def test_the_command_processes_and_cleans_up(self, listing, staff, media_bucket, tmp_path):
        data = samples.make_clip(tmp_path / "room.mp4", seconds=1).read_bytes()
        upload(listing, staff, data, kind=MediaKind.CLIP, content_type="video/mp4")
        out = StringIO()

        call_command("process_media", stdout=out)

        assert out.getvalue().strip() == (
            "Processed 1: 1 ready, 0 failed, 0 to retry. Deleted 0 abandoned or failed upload(s)."
        )


class TestSignals:
    def test_near_identical_pictures_on_other_homes_are_found(self):
        mine = make_media(make_listing(), phash=hashing.to_signed(0xF0F0F0F0F0F0F0F0))
        close = make_media(make_listing(), phash=hashing.to_signed(0xF0F0F0F0F0F0F0F7))  # 3 bits
        far = make_media(make_listing(), phash=hashing.to_signed(0x0F0F0F0F0F0F0F0F))  # 64 bits
        same_file = make_media(make_listing(), phash=0, sha256=mine.sha256)  # 32 bits, same file

        found = list(pipeline.similar_media(mine))

        assert found == [close, same_file]  # closest first
        assert [item.distance for item in found] == [3, 32]
        assert far not in found

    def test_the_same_home_listed_again_is_not_a_duplicate(self):
        old = make_listing_in(PublicationState.CLOSED_RENTED, media=False)
        make_media(old, phash=12345)
        relisted = make_media(make_listing(home=old.home), phash=12345)

        assert list(pipeline.similar_media(relisted)) == []

    def test_distance_between_the_camera_and_the_map_pin(self):
        listing = make_listing()
        listing.home.location = HSR_POINT
        listing.home.save(update_fields=["location"])
        here = make_media(listing, capture_gps="12.911600,77.638700")
        north = make_media(listing, capture_gps="12.921600,77.638700")  # 0.01° north
        unknown = make_media(listing)

        assert pipeline.capture_distance_m(here) == pytest.approx(0, abs=1)
        assert pipeline.capture_distance_m(north) == pytest.approx(1112, rel=0.01)
        assert pipeline.capture_distance_m(unknown) is None

    def test_no_distance_without_a_map_pin(self):
        media = make_media(make_listing(), capture_gps="12.911600,77.638700")

        assert media.listing.home.location is None
        assert pipeline.capture_distance_m(media) is None


class TestGuards:
    def test_the_download_stops_at_the_size_limit(self, listing, staff, media_bucket, monkeypatch):
        data = samples.jpeg_bytes()
        media, _ticket = pipeline.start_upload(
            listing, by=staff, kind=MediaKind.PHOTO, content_type="image/jpeg",
            size_bytes=len(data), room=Room.HALL,
        )  # fmt: skip
        storage.upload(media.original_key, data, content_type="image/jpeg")
        monkeypatch.setattr(rules, "MAX_PHOTO_BYTES", len(data) - 1)  # the limit fell meanwhile

        media = pipeline.finish_upload(media, by=staff)

        assert (media.status, media.failure_code) == (MediaStatus.FAILED, FailureCode.TOO_LARGE)

    def test_a_draft_without_an_owner_has_no_media_consent(self, staff):
        listing = make_listing_in(PublicationState.DRAFT, media=False, lister=None)

        refused(
            "media_consent_missing",
            pipeline.start_upload,
            listing,
            by=staff,
            kind=MediaKind.PHOTO,
            content_type="image/jpeg",
            size_bytes=10,
            room=Room.HALL,
        )

    def test_a_too_short_clip_fails(self, listing, staff, media_bucket, tmp_path, monkeypatch):
        monkeypatch.setattr(rules, "MIN_CLIP_SECONDS", 5)
        data = samples.make_clip(tmp_path / "short.mp4", seconds=1).read_bytes()
        media = upload(listing, staff, data, kind=MediaKind.CLIP, content_type="video/mp4")

        media = pipeline.process(media)

        assert (media.status, media.failure_code) == (MediaStatus.FAILED, FailureCode.TOO_SHORT)
