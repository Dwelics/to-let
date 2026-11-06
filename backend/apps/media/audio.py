"""Voice notes (P3-I14): check a recording with ffprobe and make the copy our team listens to,
with Debian's ffmpeg 7.1 in the image (the same tool and guards as clips, video.py; ADR-0004).

A phone records with MediaRecorder: WebM/Opus (Chrome, Edge, Firefox), MP4/AAC (Safari) or
Ogg/Opus (older Firefox). Untrusted input, so:
- the reader is chosen from the file's first bytes, never by ffmpeg's own guess;
- only local files may be opened (`-protocol_whitelist file`);
- every run has a timeout, and the container runs as a normal user.

The copy is AAC in MP4 ("voice.m4a", mono): every browser plays it, it carries no metadata, and
it has a real length. Chrome's WebM recordings have none, so a player can't show or seek them.
The copy stays private: a voice note is never public.
"""

from __future__ import annotations

import json
from pathlib import Path

from apps.media import rules
from apps.media.errors import MediaRejectedError
from apps.media.models import FailureCode

# The same ffmpeg runner as clips: the program found once, no shell, a timeout on every run.
from apps.media.video import _run, _seconds, _tool

MOV, MATROSKA, OGG = "mov", "matroska", "ogg"  # ffmpeg reader names: MP4, WebM, Ogg
_EBML_MAGIC = b"\x1a\x45\xdf\xa3"


def sniff_container(path: Path) -> str:
    """Which reader to use, from the first bytes (the phone's file type can lie)."""
    with path.open("rb") as file:
        head = file.read(12)
    if head[:4] == _EBML_MAGIC:
        return MATROSKA
    if head[:4] == b"OggS":
        return OGG
    if head[4:8] == b"ftyp":  # MediaRecorder's MP4 always starts with its file-type box
        return MOV
    raise MediaRejectedError(FailureCode.UNSUPPORTED_FORMAT)


def probe(path: Path, container: str) -> float | None:
    """The recording's length in seconds, or None when the file doesn't say (Chrome's WebM).
    A file without sound is refused."""
    command = [
        _tool("ffprobe"), "-v", "error", *_input(path, container),
        "-show_format", "-show_streams", "-of", "json",
    ]  # fmt: skip
    result = _run(command, timeout=rules.PROBE_TIMEOUT_SECONDS)
    if result.returncode != 0:
        raise MediaRejectedError(FailureCode.CORRUPT)
    data = json.loads(result.stdout or b"{}")
    sounds = [stream for stream in data.get("streams", []) if stream.get("codec_type") == "audio"]
    if not sounds:
        raise MediaRejectedError(FailureCode.NO_AUDIO)
    return _seconds(data.get("format", {}).get("duration")) or _seconds(sounds[0].get("duration"))


def transcode(source: Path, container: str, destination: Path) -> None:
    """Our copy: AAC mono in MP4, at most MAX_VOICE_SECONDS + 2 s, no metadata, sound only."""
    command = [
        _tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
        *_input(source, container),
        # Only the first sound stream; no video, subtitles, data, metadata or chapters.
        "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
        "-t", str(rules.MAX_VOICE_SECONDS + 2), "-ac", "1",
        "-c:a", "aac", "-b:a", rules.VOICE_BITRATE,
        "-movflags", "+faststart", "-f", "mp4", "-y", str(destination),
    ]  # fmt: skip
    result = _run(command, timeout=rules.TRANSCODE_TIMEOUT_SECONDS)
    if result.returncode != 0:
        raise MediaRejectedError(FailureCode.CORRUPT)


def _input(path: Path, container: str) -> list[str]:
    if container not in {MOV, MATROSKA, OGG}:
        raise ValueError(f"unknown container {container!r}")
    return ["-protocol_whitelist", "file", "-f", container, "-i", str(path)]
