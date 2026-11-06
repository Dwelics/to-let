"""Clips: the container check, ffprobe facts, the 720p H.264 copy (no audio, no metadata)."""

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from apps.media import video
from apps.media.errors import MediaRejectedError, ToolError
from apps.media.models import FailureCode
from apps.media.tests import samples


def ffprobe(path) -> dict:
    command = [video._tool("ffprobe"), "-v", "error", "-show_format", "-show_streams"]
    result = subprocess.run(
        [*command, "-of", "json", str(path)], capture_output=True, check=True, timeout=60
    )
    return json.loads(result.stdout)


def streams(info: dict, kind: str) -> list[dict]:
    return [stream for stream in info["streams"] if stream["codec_type"] == kind]


@pytest.fixture
def clip(tmp_path):
    return samples.make_clip(tmp_path / "phone.mp4")


# --- Which reader -----------------------------------------------------------------------------


def test_mp4_and_webm_are_recognised(tmp_path, clip):
    webm = samples.make_clip(tmp_path / "chrome.webm", container="webm", seconds=1)

    assert video.sniff_container(clip) == video.MOV
    assert video.sniff_container(webm) == video.MATROSKA


@pytest.mark.parametrize(
    "data",
    [
        b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:10.0,\nfile:///etc/passwd\n",  # HLS trick
        b"\xff\xd8\xff\xe0 a jpeg",
        b"",
    ],
    ids=["playlist", "jpeg", "empty"],
)
def test_anything_else_is_refused_before_ffmpeg_runs(tmp_path, data):
    path = tmp_path / "upload.mp4"
    path.write_bytes(data)

    with pytest.raises(MediaRejectedError) as error:
        video.sniff_container(path)

    assert error.value.code == FailureCode.UNSUPPORTED_FORMAT


def test_forcing_the_mp4_reader_on_a_playlist_reads_nothing(tmp_path):
    playlist = tmp_path / "upload.mp4"
    playlist.write_bytes(b"#EXTM3U\n#EXTINF:10.0,\nfile:///etc/passwd\n")

    with pytest.raises(MediaRejectedError) as error:
        video.probe(playlist, video.MOV)

    assert error.value.code == FailureCode.CORRUPT


def test_only_local_files_may_be_opened():
    arguments = video._input(Path("clip.mp4"), video.MOV)

    assert arguments[:2] == ["-protocol_whitelist", "file"]
    with pytest.raises(ValueError, match="unknown container"):
        video._input(Path("clip.mp4"), "hls")


# --- Facts from the camera ------------------------------------------------------------------------


def test_probe_reads_length_size_gps_and_time(clip):
    info = video.probe(clip, video.MOV)

    assert info.duration == pytest.approx(2.0, abs=0.1)
    assert (info.width, info.height) == (1280, 720)
    assert info.gps == pytest.approx(samples.HSR_GPS, abs=1e-6)
    assert info.captured_at == datetime(2026, 11, 1, 5, 0, tzinfo=UTC)


def test_a_phone_held_upright_is_portrait(tmp_path):
    upright = samples.make_clip(tmp_path / "upright.mp4", rotation=90)

    info = video.probe(upright, video.MOV)

    assert (info.width, info.height) == (720, 1280)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+12.9116+077.6387/", (12.9116, 77.6387)),
        ("+12.9116+077.6387+921.000/", (12.9116, 77.6387)),  # iPhone: with altitude
        ("-33.8688-151.2093/", (-33.8688, -151.2093)),
        ("+00.0000+000.0000/", None),  # no fix
        ("+95.0000+077.0000/", None),  # out of range
        ("somewhere", None),
        (None, None),
    ],
)
def test_iso6709_locations(raw, expected):
    assert video._iso6709(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-11-01T05:00:00.000000Z", datetime(2026, 11, 1, 5, 0, tzinfo=UTC)),
        ("2026-11-01 05:00:00", datetime(2026, 11, 1, 5, 0, tzinfo=UTC)),  # MP4 = UTC
        ("1904-01-01T00:00:00Z", None),  # QuickTime's "no date" value
        ("2099-01-01T00:00:00Z", None),
        ("yesterday", None),
    ],
)
def test_capture_times(raw, expected):
    assert video._iso_time(raw) == expected


# --- The public copy ------------------------------------------------------------------------------


def test_the_copy_is_720p_h264_without_audio_or_metadata(tmp_path):
    source = samples.make_clip(tmp_path / "big.mp4", size="1920x1080")
    copy = tmp_path / "copy.mp4"

    video.transcode(source, video.MOV, copy)

    info = ffprobe(copy)
    (picture,) = streams(info, "video")
    assert (picture["codec_name"], picture["width"], picture["height"]) == ("h264", 1280, 720)
    assert picture["pix_fmt"] == "yuv420p"
    assert streams(info, "audio") == []
    tags = {key.lower() for key in info["format"].get("tags", {})}
    assert not tags & {"location", "location-eng", "creation_time"}
    assert samples.HSR_ISO6709.encode() not in copy.read_bytes()


def test_an_upright_clip_stays_upright(tmp_path):
    source = samples.make_clip(tmp_path / "upright.mp4", rotation=90)
    copy = tmp_path / "copy.mp4"

    video.transcode(source, video.MOV, copy)

    (picture,) = streams(ffprobe(copy), "video")
    assert (picture["width"], picture["height"]) == (720, 1280)
    assert not picture.get("side_data_list")  # turned for real, not just labelled


@pytest.mark.parametrize("size", ["640x360", "650x367"])
def test_small_clips_are_not_enlarged_and_sizes_stay_even(tmp_path, size):
    source = samples.make_clip(tmp_path / "small.mp4", size=size, seconds=1)
    copy = tmp_path / "copy.mp4"
    source_width, source_height = (int(part) for part in size.split("x"))

    video.transcode(source, video.MOV, copy)

    (picture,) = streams(ffprobe(copy), "video")
    width, height = picture["width"], picture["height"]
    assert width % 2 == height % 2 == 0  # H.264 with yuv420p needs even sizes
    assert source_width - 2 <= width <= source_width  # never enlarged, only rounded
    assert source_height - 2 <= height <= source_height


def test_a_still_frame_for_the_thumbnail(tmp_path, clip):
    frame = tmp_path / "frame.png"

    video.still_frame(clip, frame, at_seconds=1.0)

    with Image.open(frame) as picture:
        assert (picture.format, picture.size) == ("PNG", (1280, 720))


def test_a_broken_clip_is_corrupt(tmp_path, clip):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(clip.read_bytes()[:400])  # the start of the file only

    with pytest.raises(MediaRejectedError) as error:
        video.transcode(broken, video.MOV, tmp_path / "copy.mp4")

    assert error.value.code == FailureCode.CORRUPT


def test_a_tool_that_hangs_is_a_retryable_error(monkeypatch, clip):
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs["timeout"])

    monkeypatch.setattr(video.subprocess, "run", hang)

    with pytest.raises(ToolError, match="took longer"):
        video.probe(clip, video.MOV)


def test_frames_bigger_than_8k_are_refused(monkeypatch, clip):
    monkeypatch.setattr(video.rules, "MAX_VIDEO_FRAME_PIXELS", 1280 * 720 - 1)

    with pytest.raises(MediaRejectedError) as error:
        video.probe(clip, video.MOV)

    assert error.value.code == FailureCode.TOO_MANY_PIXELS


def test_a_missing_ffmpeg_is_a_retryable_error(monkeypatch):
    video._tool.cache_clear()
    monkeypatch.setattr(video.shutil, "which", lambda name: None)

    try:
        with pytest.raises(ToolError, match="not installed"):
            video._tool("ffmpeg")
    finally:
        video._tool.cache_clear()  # the next test finds the real one again
