"""Sample files for the media tests. TEST DATA ONLY: made-up pictures, a fake camera, and a
GPS point near HSR Layout. No Django imports, so the pHash cross-check can import it too."""

from __future__ import annotations

import io
import random
import shutil
import subprocess
from pathlib import Path

from PIL import ExifTags, Image, ImageDraw, ImageFilter

Base, GPS = ExifTags.Base, ExifTags.GPS

HSR_GPS = (12.9116, 77.6387)  # 12° 54' 41.76" N, 77° 38' 19.32" E
HSR_ISO6709 = "+12.9116+077.6387/"
SECRET_COMMENT = b"Owner Ramesh 9876543210"  # personal data that must never reach a public copy


def scene(size: tuple[int, int] = (1200, 900), *, seed: int = 1) -> Image.Image:
    """A made-up 'room': coloured blocks and circles (sharp edges, so it isn't 'blurry')."""
    rng = random.Random(seed)
    image = Image.new("RGB", size, tuple(rng.randrange(80, 200) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    width, height = size
    for _ in range(30):
        x0, x1 = sorted(rng.randrange(width) for _ in range(2))
        y0, y1 = sorted(rng.randrange(height) for _ in range(2))
        shape = rng.choice([draw.rectangle, draw.ellipse])
        shape([x0, y0, x1, y1], fill=tuple(rng.randrange(256) for _ in range(3)))
    return image


def blurred(image: Image.Image, radius: float = 6) -> Image.Image:
    return image.filter(ImageFilter.GaussianBlur(radius))


def camera_exif(
    *,
    gps: tuple[float, float] | None = HSR_GPS,
    taken: str | None = "2026:11:01 10:30:00",
    offset: str | None = "+05:30",
    orientation: int | None = None,
) -> Image.Exif:
    """EXIF like a phone writes: make/model/serial, capture time, GPS."""
    exif = Image.Exif()
    exif[Base.Make] = "TestCam"
    exif[Base.Model] = "Phone X"
    if orientation is not None:
        exif[Base.Orientation] = orientation
    details = {Base.BodySerialNumber: "SN-123456"}
    if taken is not None:
        details[Base.DateTimeOriginal] = taken
    if offset is not None:
        details[Base.OffsetTimeOriginal] = offset
    exif[Base.ExifOffset] = details
    if gps is not None:
        exif[Base.GPSInfo] = gps_ifd(*gps)
    return exif


def gps_ifd(latitude: float, longitude: float) -> dict:
    return {
        GPS.GPSLatitudeRef: "N" if latitude >= 0 else "S",
        GPS.GPSLatitude: _dms(abs(latitude)),
        GPS.GPSLongitudeRef: "E" if longitude >= 0 else "W",
        GPS.GPSLongitude: _dms(abs(longitude)),
    }


def _dms(value: float) -> tuple[float, float, float]:
    degrees = int(value)
    minutes = int((value - degrees) * 60)
    seconds = round(((value - degrees) * 60 - minutes) * 60, 4)
    return float(degrees), float(minutes), seconds


def jpeg_bytes(image: Image.Image | None = None, *, exif: Image.Exif | None = None, **kw) -> bytes:
    image = image or scene()
    exif = exif if exif is not None else camera_exif(**kw)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90, exif=exif.tobytes(), comment=SECRET_COMMENT)
    return buffer.getvalue()


def image_bytes(image: Image.Image, image_format: str, **params) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, image_format, **params)
    return buffer.getvalue()


# --- Clips (ffmpeg's built-in test pattern) -------------------------------------------------


def make_clip(
    path: Path,
    *,
    size: str = "1280x720",
    seconds: float = 2.0,
    rotation: int | None = None,
    location: str | None = HSR_ISO6709,
    creation_time: str | None = "2026-11-01T05:00:00Z",
    audio: bool = True,
    container: str = "mp4",
) -> Path:
    """Write a test clip like a phone's: H.264 (or VP9 for webm) + audio + location tag."""
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg, "ffmpeg comes with the Docker image"
    raw = path.with_name(f"raw-{path.name}")
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi"]
    command += ["-i", f"testsrc2=size={size}:rate=30"]
    if audio:
        command += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
    command += ["-t", str(seconds), "-pix_fmt", "yuv420p"]
    if container == "webm":
        command += ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8"]
        command += ["-c:a", "libopus"] if audio else []
    else:
        command += ["-c:v", "libx264", "-preset", "ultrafast"]
        command += ["-c:a", "aac"] if audio else []
    if location:
        command += ["-metadata", f"location={location}"]
    if creation_time:
        command += ["-metadata", f"creation_time={creation_time}"]
    command += ["-y", str(raw if rotation else path)]
    subprocess.run(command, check=True, capture_output=True, timeout=120)
    if rotation:
        rotate = [ffmpeg, "-hide_banner", "-loglevel", "error", "-display_rotation"]
        rotate += [str(rotation), "-i", str(raw), "-c", "copy", "-y", str(path)]
        subprocess.run(rotate, check=True, capture_output=True, timeout=120)
        raw.unlink()
    return path


# --- Voice notes (a tone stands in for a voice) ---------------------------------------------


def make_recording(
    path: Path, *, container: str = "webm", seconds: float = 3.0, tags: bool = True
) -> Path:
    """A voice note like a phone's MediaRecorder writes (P3-I14): WebM/Opus WITHOUT a length
    (as Chrome writes it: a "live" file), Ogg/Opus (older Firefox) or fragmented MP4/AAC
    (Safari). `tags` adds a comment and a place, which our copy must not keep."""
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg, "ffmpeg comes with the Docker image"
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi"]
    command += ["-i", "sine=frequency=220:sample_rate=48000", "-t", str(seconds)]
    if tags:
        command += ["-metadata", f"comment={SECRET_COMMENT.decode()}"]
        command += ["-metadata", f"location={HSR_ISO6709}"]
    command += {
        "webm": ["-c:a", "libopus", "-b:a", "32k", "-live", "1", "-f", "webm"],
        "ogg": ["-c:a", "libopus", "-b:a", "32k", "-f", "ogg"],
        "mp4": [
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-movflags",
            "+frag_keyframe+empty_moov",
            "-f",
            "mp4",
        ],
    }[container]
    subprocess.run([*command, "-y", str(path)], check=True, capture_output=True, timeout=120)
    return path
