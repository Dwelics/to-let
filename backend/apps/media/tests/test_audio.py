"""Voice notes (P3-I14): the recorder formats, the length, the AAC copy (mono, no metadata)."""

import subprocess
from pathlib import Path

import pytest

from apps.media import audio, rules, video
from apps.media.errors import MediaRejectedError, ToolError
from apps.media.models import FailureCode
from apps.media.tests import samples
from apps.media.tests.test_video import ffprobe, streams


@pytest.fixture
def chrome_note(tmp_path):
    """What Chrome's MediaRecorder writes: WebM/Opus without a length."""
    return samples.make_recording(tmp_path / "note.webm")


# --- Which reader -----------------------------------------------------------------------------


def test_the_three_recorder_formats_are_recognised(tmp_path, chrome_note):
    ogg = samples.make_recording(tmp_path / "note.ogg", container="ogg", seconds=1)
    mp4 = samples.make_recording(tmp_path / "note.mp4", container="mp4", seconds=1)

    assert audio.sniff_container(chrome_note) == audio.MATROSKA
    assert audio.sniff_container(ogg) == audio.OGG
    assert audio.sniff_container(mp4) == audio.MOV


@pytest.mark.parametrize(
    "data",
    [
        b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:10.0,\nfile:///etc/passwd\n",  # HLS trick
        b"RIFF\x24\x00\x00\x00WAVEfmt ",  # WAV: MediaRecorder never makes it
        b"\xff\xd8\xff\xe0 a jpeg",
        b"",
    ],
    ids=["playlist", "wav", "jpeg", "empty"],
)
def test_anything_else_is_refused_before_ffmpeg_runs(tmp_path, data):
    path = tmp_path / "note.webm"
    path.write_bytes(data)

    with pytest.raises(MediaRejectedError) as error:
        audio.sniff_container(path)

    assert error.value.code == FailureCode.UNSUPPORTED_FORMAT


def test_only_local_files_may_be_opened():
    arguments = audio._input(Path("note.ogg"), audio.OGG)

    assert arguments[:2] == ["-protocol_whitelist", "file"]
    with pytest.raises(ValueError, match="unknown container"):
        audio._input(Path("note.ogg"), "hls")


# --- The length -----------------------------------------------------------------------------------


def test_chromes_webm_has_no_length_the_others_do(tmp_path, chrome_note):
    ogg = samples.make_recording(tmp_path / "note.ogg", container="ogg")
    mp4 = samples.make_recording(tmp_path / "note.mp4", container="mp4")

    assert audio.probe(chrome_note, audio.MATROSKA) is None
    assert audio.probe(ogg, audio.OGG) == pytest.approx(3.0, abs=0.1)
    assert audio.probe(mp4, audio.MOV) == pytest.approx(3.0, abs=0.1)


def test_a_file_without_sound_is_refused(tmp_path):
    silent_film = samples.make_clip(tmp_path / "film.mp4", seconds=1, audio=False)

    with pytest.raises(MediaRejectedError) as error:
        audio.probe(silent_film, audio.MOV)

    assert error.value.code == FailureCode.NO_AUDIO


def test_a_broken_file_is_corrupt(tmp_path):
    broken = tmp_path / "note.ogg"
    broken.write_bytes(b"OggS" + b"\x00" * 200)

    with pytest.raises(MediaRejectedError) as error:
        audio.probe(broken, audio.OGG)

    assert error.value.code == FailureCode.CORRUPT


# --- The copy our team listens to ----------------------------------------------------------------


def test_the_copy_is_mono_aac_with_a_length_and_no_metadata(tmp_path, chrome_note):
    copy = tmp_path / "voice.m4a"

    audio.transcode(chrome_note, audio.MATROSKA, copy)

    info = ffprobe(copy)
    (sound,) = streams(info, "audio")
    assert (sound["codec_name"], sound["channels"]) == ("aac", 1)
    assert streams(info, "video") == []
    assert float(info["format"]["duration"]) == pytest.approx(3.0, abs=0.1)  # a real length
    tags = {key.lower() for key in info["format"].get("tags", {})}
    assert not tags & {"comment", "location", "location-eng"}
    assert samples.SECRET_COMMENT not in copy.read_bytes()
    assert samples.HSR_ISO6709.encode() not in copy.read_bytes()
    assert audio.probe(copy, audio.MOV) == pytest.approx(3.0, abs=0.1)


def test_only_the_sound_of_a_film_is_kept(tmp_path):
    film = samples.make_clip(tmp_path / "film.mp4", seconds=1)  # video + sound
    copy = tmp_path / "voice.m4a"

    audio.transcode(film, audio.MOV, copy)

    assert [s["codec_type"] for s in ffprobe(copy)["streams"]] == ["audio"]


def test_the_copy_is_cut_after_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(rules, "MAX_VOICE_SECONDS", 1)  # cut at 1 + 2 s
    long_note = samples.make_recording(tmp_path / "long.ogg", container="ogg", seconds=6)
    copy = tmp_path / "voice.m4a"

    audio.transcode(long_note, audio.OGG, copy)

    assert audio.probe(copy, audio.MOV) == pytest.approx(3.0, abs=0.1)


def test_a_broken_recording_cannot_be_copied(tmp_path, chrome_note):
    broken = tmp_path / "broken.webm"
    broken.write_bytes(chrome_note.read_bytes()[:60])  # the header only

    with pytest.raises(MediaRejectedError) as error:
        audio.transcode(broken, audio.MATROSKA, tmp_path / "voice.m4a")

    assert error.value.code == FailureCode.CORRUPT


def test_a_tool_that_hangs_is_a_retryable_error(monkeypatch, chrome_note):
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs["timeout"])

    monkeypatch.setattr(video.subprocess, "run", hang)

    with pytest.raises(ToolError, match="took longer"):
        audio.probe(chrome_note, audio.MATROSKA)
