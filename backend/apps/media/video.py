"""Video clips: check them with ffprobe, make the public 720p H.264 copy and a still frame with
ffmpeg (Debian's ffmpeg 7.1 in the image; ADR-0004). A management command runs this until the
background jobs exist (P3-I08).

Untrusted input, so:
- only the MP4/MOV and Matroska/WebM readers are used, chosen from the file's first bytes, never
  by ffmpeg's own guess (a playlist disguised as a video could make it read other files or URLs);
- only local files may be opened (`-protocol_whitelist file`);
- every run has a timeout, and the container runs as a normal user.
The public copy has no audio (voices are personal data, and it saves data) and no metadata: no
location, no dates. The camera's GPS point and time are read first and kept, encrypted.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from apps.media import rules
from apps.media.errors import MediaRejectedError, ToolError
from apps.media.models import FailureCode

MOV, MATROSKA = "mov", "matroska"  # ffmpeg reader names: MP4/MOV/3GP and MKV/WebM
_MOV_FIRST_BOXES = {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"}
_EBML_MAGIC = b"\x1a\x45\xdf\xa3"
# Short side at most 720 (never enlarged), long side scaled to keep the shape, both even.
# iw/ih already see the picture upright: ffmpeg applies the phone's rotation first.
_SCALE = (
    "scale=w='if(gte(iw,ih),-2,trunc(min(720,iw)/2)*2)'"
    ":h='if(gte(iw,ih),trunc(min(720,ih)/2)*2,-2)',format=yuv420p"
)
_ISO6709 = re.compile(r"^([+-]\d{1,2}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)")


@dataclass(frozen=True)
class ClipInfo:
    duration: float | None  # seconds; some WebM files don't say
    width: int  # upright
    height: int
    captured_at: datetime | None
    gps: tuple[float, float] | None


def sniff_container(path: Path) -> str:
    """Which reader to use, from the first bytes (the uploader's file name and type can lie)."""
    with path.open("rb") as file:
        head = file.read(12)
    if head[:4] == _EBML_MAGIC:
        return MATROSKA
    if head[4:8] in _MOV_FIRST_BOXES:
        return MOV
    raise MediaRejectedError(FailureCode.UNSUPPORTED_FORMAT)


def probe(path: Path, container: str) -> ClipInfo:
    command = [
        _tool("ffprobe"), "-v", "error", *_input(path, container),
        "-show_format", "-show_streams", "-of", "json",
    ]  # fmt: skip
    result = _run(command, timeout=rules.PROBE_TIMEOUT_SECONDS)
    if result.returncode != 0:
        raise MediaRejectedError(FailureCode.CORRUPT)
    data = json.loads(result.stdout or b"{}")
    videos = [
        stream
        for stream in data.get("streams", [])
        if stream.get("codec_type") == "video"
        and not stream.get("disposition", {}).get("attached_pic")
    ]
    if not videos:
        raise MediaRejectedError(FailureCode.NO_VIDEO)
    stream, file_format = videos[0], data.get("format", {})
    width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise MediaRejectedError(FailureCode.CORRUPT)
    if width * height > rules.MAX_VIDEO_FRAME_PIXELS:
        raise MediaRejectedError(FailureCode.TOO_MANY_PIXELS)
    if _rotation(stream) % 180 == 90:
        width, height = height, width
    tags = {key.lower(): value for key, value in (stream.get("tags") or {}).items()}
    tags.update({key.lower(): value for key, value in (file_format.get("tags") or {}).items()})
    return ClipInfo(
        duration=_seconds(file_format.get("duration")) or _seconds(stream.get("duration")),
        width=width,
        height=height,
        captured_at=_iso_time(tags.get("com.apple.quicktime.creationdate"))
        or _iso_time(tags.get("creation_time")),
        gps=_iso6709(tags.get("com.apple.quicktime.location.iso6709") or tags.get("location")),
    )


def transcode(source: Path, container: str, destination: Path) -> None:
    """The public copy: 720p H.264 MP4, at most MAX_CLIP_SECONDS + 1 s, no audio, no metadata."""
    command = [
        _tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
        *_input(source, container),
        # Only the first video stream; no audio, subtitles, data, metadata or chapters.
        "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
        "-t", str(rules.MAX_CLIP_SECONDS + 1), "-vf", _SCALE,
        "-c:v", "libx264", "-preset", rules.VIDEO_PRESET, "-crf", str(rules.VIDEO_CRF),
        "-maxrate", rules.VIDEO_MAX_RATE, "-bufsize", rules.VIDEO_BUFFER_SIZE,
        "-profile:v", "high", "-fpsmax", str(rules.VIDEO_MAX_FPS),
        "-movflags", "+faststart", "-f", "mp4", "-y", str(destination),
    ]  # fmt: skip
    result = _run(command, timeout=rules.TRANSCODE_TIMEOUT_SECONDS)
    if result.returncode != 0:
        raise MediaRejectedError(FailureCode.CORRUPT)


def still_frame(video: Path, destination: Path, *, at_seconds: float) -> None:
    """One frame of our own MP4 copy as a PNG (for the thumbnail and the fingerprints)."""
    command = [
        _tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-threads", "1",  # one frame needs one core; several are cut side by side (D-68)
        "-ss", f"{max(at_seconds, 0):.3f}", *_input(video, MOV),
        "-frames:v", "1", "-f", "image2", "-c:v", "png", "-update", "1", "-y", str(destination),
    ]  # fmt: skip
    result = _run(command, timeout=rules.PROBE_TIMEOUT_SECONDS)
    if result.returncode != 0 or not destination.exists():
        raise MediaRejectedError(FailureCode.CORRUPT)


# --- Helpers -------------------------------------------------------------------------------


@cache
def _tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise ToolError(f"{name} is not installed (it comes with the Docker image).")
    return path


def _input(path: Path, container: str) -> list[str]:
    if container not in {MOV, MATROSKA}:
        raise ValueError(f"unknown container {container!r}")
    return ["-protocol_whitelist", "file", "-f", container, "-i", str(path)]


def _run(command: list[str], *, timeout: int) -> subprocess.CompletedProcess:
    try:
        # A fixed program found by shutil.which, no shell; the only outside values are paths
        # of temporary files we created.
        return subprocess.run(  # noqa: S603
            command, capture_output=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{Path(command[0]).name} took longer than {timeout} s") from exc


def _rotation(stream: dict) -> int:
    for side_data in stream.get("side_data_list") or []:
        if "rotation" in side_data:
            try:
                return abs(int(float(side_data["rotation"])))
            except TypeError, ValueError:
                return 0
    return 0


def _seconds(raw) -> float | None:
    try:
        value = float(raw)
    except TypeError, ValueError:
        return None
    return value if value > 0 else None


def _iso_time(raw) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        when = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)  # MP4 creation times are UTC by definition
    if when.year < 2000 or when > datetime.now(UTC):
        return None  # 1904/1970 placeholders, or a wrong clock
    return when


def _iso6709(raw) -> tuple[float, float] | None:
    """'+12.9116+077.6387/' (Android) or '+12.9116+077.6387+921.000/' (iPhone) -> (lat, lon)."""
    match = _ISO6709.match(raw.strip()) if isinstance(raw, str) else None
    if match is None:
        return None
    latitude, longitude = float(match.group(1)), float(match.group(2))
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180) or latitude == longitude == 0:
        return None
    return round(latitude, 6), round(longitude, 6)
