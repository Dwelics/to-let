"""Photos from phones: decode them safely, keep the EXIF facts we need, and make public copies
that carry no metadata at all (plan §13.6; ADR-0004).

Untrusted input, so:
- only the JPEG, PNG and WebP readers are allowed (Pillow has many old readers we never need);
- the pixel count is checked before decoding (decompression bombs); big JPEGs are decoded at a
  reduced scale ("draft"), which is fast and uses little memory;
- broken EXIF never fails an upload: we just learn nothing from it.

Kept from the EXIF: the capture time and the GPS point (stored encrypted, used only to compare
with the map pin). The public WebP copies get pixels and the colour profile only: no EXIF, no
XMP, no comments. The orientation is applied to the pixels first, so copies stand upright.
"""

from __future__ import annotations

import io
import math
import re
import warnings
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import ExifTags, Image, ImageFilter, ImageStat, UnidentifiedImageError

from apps.media import hashing, rules
from apps.media.errors import MediaRejectedError
from apps.media.models import FailureCode

ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
# Phones in Bengaluru: an EXIF time without a UTC offset is taken as India time (an assumption).
INDIA = ZoneInfo("Asia/Kolkata")
_EARLIEST_CAPTURE = datetime(2000, 1, 1, tzinfo=UTC)
_OFFSET = re.compile(r"^([+-])(\d{2}):(\d{2})$")
# 4-neighbour Laplacian. Its values (-1020..1020) are divided by 8 and shifted by 128, so they
# fit in 8 bits without clipping; the variance is multiplied back by 8 * 8 afterwards.
_LAPLACIAN = ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=8, offset=128)
_LAPLACIAN_VARIANCE_FACTOR = 64
_EXIF_ERRORS = (KeyError, TypeError, ValueError, OSError, SyntaxError, ZeroDivisionError)
# EXIF orientation -> the turn that makes the picture upright (as ImageOps.exif_transpose).
_UPRIGHT = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


@dataclass(frozen=True)
class Still:
    """A decoded, upright picture and what its file told us."""

    image: Image.Image  # upright RGB (a big JPEG is already reduced: still >= the display size)
    width: int  # upright size of the original file
    height: int
    captured_at: datetime | None
    gps: tuple[float, float] | None
    icc_profile: bytes | None


@dataclass(frozen=True)
class Analysis:
    phash: int  # unsigned 64-bit
    blur_score: float
    brightness: float


def open_photo(path: Path) -> Still:
    with warnings.catch_warnings():
        # Pillow already reads the EXIF while opening, and only warns if it is broken: broken
        # EXIF just means we learn nothing from it (see _exif_value).
        warnings.simplefilter("ignore", UserWarning)
        # Pillow only warns for pictures a little over its limit; we refuse them.
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            image = Image.open(path, formats=ALLOWED_FORMATS)
        except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
            raise MediaRejectedError(FailureCode.TOO_MANY_PIXELS) from exc
        except UnidentifiedImageError as exc:
            raise MediaRejectedError(FailureCode.UNSUPPORTED_FORMAT) from exc
        except (OSError, SyntaxError, ValueError) as exc:
            raise MediaRejectedError(FailureCode.CORRUPT) from exc
    with image:
        limit = rules.MAX_JPEG_PIXELS if image.format == "JPEG" else rules.MAX_OTHER_PIXELS
        if image.width * image.height > limit:
            raise MediaRejectedError(FailureCode.TOO_MANY_PIXELS)
        exif = _read_exif(image)
        orientation = _exif_value(lambda: exif.get(ExifTags.Base.Orientation))
        turn = _UPRIGHT.get(orientation) if isinstance(orientation, int) else None
        width, height = image.size
        if orientation in (5, 6, 7, 8):  # stored on its side
            width, height = height, width
        if image.format == "JPEG":
            image.draft("RGB", (rules.DISPLAY_LONG_SIDE, rules.DISPLAY_LONG_SIDE))
        try:
            image.load()
            upright = image.transpose(turn) if turn is not None else image.copy()
            rgb = _to_rgb(upright)
        except (OSError, SyntaxError, ValueError) as exc:  # truncated or broken pixel data
            raise MediaRejectedError(FailureCode.CORRUPT) from exc
        return Still(
            image=rgb,
            width=width,
            height=height,
            captured_at=_exif_value(lambda: _captured_at(exif)),
            gps=_exif_value(lambda: _gps(exif)),
            icc_profile=image.info.get("icc_profile") or None,
        )


def analyse(image: Image.Image) -> Analysis:
    """Fingerprint + quality scores of an upright picture."""
    grey = image.convert("L")
    grey.thumbnail((rules.QUALITY_LONG_SIDE, rules.QUALITY_LONG_SIDE), Image.Resampling.LANCZOS)
    brightness = ImageStat.Stat(grey).mean[0]
    return Analysis(
        phash=hashing.phash(image),
        blur_score=round(laplacian_variance(grey), 2),
        brightness=round(brightness, 2),
    )


def laplacian_variance(grey: Image.Image) -> float:
    """Sharpness: the variance of the Laplacian (edges). Low = blurry, shaky or flat."""
    width, height = grey.size
    if width < 3 or height < 3:
        return 0.0
    edges = grey.filter(_LAPLACIAN).crop((1, 1, width - 1, height - 1))  # the border is unfiltered
    return ImageStat.Stat(edges).var[0] * _LAPLACIAN_VARIANCE_FACTOR


def webp_copy(still: Still, *, long_side: int, quality: int) -> bytes:
    """A smaller WebP copy (never enlarged) with no metadata except the colour profile."""
    copy = still.image.copy()
    copy.thumbnail((long_side, long_side), Image.Resampling.LANCZOS)
    copy.info = {}  # drop EXIF, XMP, comments... whatever the decoder kept
    params: dict = {"quality": quality, "method": 4}
    if still.icc_profile:
        params["icc_profile"] = still.icc_profile
    buffer = io.BytesIO()
    copy.save(buffer, "WEBP", **params)
    return buffer.getvalue()


# --- EXIF ----------------------------------------------------------------------------------


def _read_exif(image: Image.Image) -> Image.Exif:
    return _exif_value(image.getexif) or Image.Exif()


def _exif_value(read):
    """Run one EXIF read; broken EXIF counts as 'not there'. Pillow reports some broken EXIF
    with a warning ("Corrupt EXIF data") instead of an error: here it means the same."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        try:
            return read()
        except _EXIF_ERRORS:
            return None


def _captured_at(exif: Image.Exif) -> datetime | None:
    details = exif.get_ifd(ExifTags.IFD.Exif)
    raw = details.get(ExifTags.Base.DateTimeOriginal) or exif.get(ExifTags.Base.DateTime)
    if not isinstance(raw, str):
        return None
    try:
        local = datetime.strptime(raw.strip("\x00 "), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    when = local.replace(tzinfo=_utc_offset(details.get(ExifTags.Base.OffsetTimeOriginal)))
    if when < _EARLIEST_CAPTURE or when > datetime.now(UTC) + timedelta(days=1):
        return None  # a camera clock that was never set, or nonsense
    return when


def _utc_offset(raw) -> timezone | ZoneInfo:
    match = _OFFSET.match(raw.strip("\x00 ")) if isinstance(raw, str) else None
    if match is None:
        return INDIA
    sign = -1 if match.group(1) == "-" else 1
    return timezone(sign * timedelta(hours=int(match.group(2)), minutes=int(match.group(3))))


def _gps(exif: Image.Exif) -> tuple[float, float] | None:
    info = exif.get_ifd(ExifTags.IFD.GPSInfo)
    latitude = _degrees(info.get(ExifTags.GPS.GPSLatitude), info.get(ExifTags.GPS.GPSLatitudeRef))
    longitude = _degrees(
        info.get(ExifTags.GPS.GPSLongitude), info.get(ExifTags.GPS.GPSLongitudeRef)
    )
    if latitude is None or longitude is None:
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180) or latitude == longitude == 0:
        return None  # out of range, or 0,0 (no fix)
    return round(latitude, 6), round(longitude, 6)


def _degrees(value, ref) -> float | None:
    try:
        degrees, minutes, seconds = (float(part) for part in value)
    except TypeError, ValueError, ZeroDivisionError:
        return None
    result = degrees + minutes / 60 + seconds / 3600
    if not math.isfinite(result):
        return None
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", errors="ignore")
    south_or_west = str(ref or "").strip("\x00 ").upper() in {"S", "W"}
    return -result if south_or_west else result


def _to_rgb(image: Image.Image) -> Image.Image:
    if image.mode == "RGB":
        return image
    if image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")
