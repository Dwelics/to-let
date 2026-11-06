"""Photos: safe decoding, the EXIF we keep, public copies WITHOUT metadata, quality scores."""

import io
import random
from datetime import UTC, datetime, timedelta, timezone

import pytest
from PIL import Image, ImageCms
from PIL.TiffImagePlugin import IFDRational

from apps.media import images, rules
from apps.media.errors import MediaRejectedError
from apps.media.models import FailureCode
from apps.media.tests import samples

IST = timezone(timedelta(hours=5, minutes=30))
# WebP container chunks that carry pixels or the colour profile. Anything else (EXIF, XMP) fails.
PIXEL_CHUNKS = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ICCP"}


def write(tmp_path, data: bytes, name: str = "upload"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def open_bytes(tmp_path, data: bytes) -> images.Still:
    return images.open_photo(write(tmp_path, data))


def webp_chunks(data: bytes) -> list[bytes]:
    """The chunk names of a WebP (RIFF) file."""
    assert data[:4] == b"RIFF"
    assert data[8:12] == b"WEBP"
    chunks, offset = [], 12
    while offset + 8 <= len(data):
        name, size = (
            data[offset : offset + 4],
            int.from_bytes(data[offset + 4 : offset + 8], "little"),
        )
        chunks.append(name)
        offset += 8 + size + (size % 2)
    return chunks


def rejected(tmp_path, data: bytes) -> FailureCode:
    with pytest.raises(MediaRejectedError) as error:
        open_bytes(tmp_path, data)
    return error.value.code


# --- What we keep from the camera ----------------------------------------------------------


def test_reads_the_capture_time_and_gps(tmp_path):
    still = open_bytes(tmp_path, samples.jpeg_bytes())

    assert still.captured_at == datetime(2026, 11, 1, 10, 30, tzinfo=IST)
    assert still.gps == pytest.approx(samples.HSR_GPS, abs=1e-6)
    assert (still.width, still.height) == (1200, 900)


def test_south_and_west_are_negative(tmp_path):
    still = open_bytes(tmp_path, samples.jpeg_bytes(gps=(-33.8688, -151.2093)))

    assert still.gps == pytest.approx((-33.8688, -151.2093), abs=1e-6)


def test_a_time_without_utc_offset_is_india_time(tmp_path):
    still = open_bytes(tmp_path, samples.jpeg_bytes(offset=None))

    assert still.captured_at == datetime(2026, 11, 1, 5, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "taken",
    ["1970:01:01 00:00:00", "2099:01:01 00:00:00", "not a date", "0000:00:00 00:00:00"],
)
def test_a_wrong_camera_clock_is_ignored(tmp_path, taken):
    assert open_bytes(tmp_path, samples.jpeg_bytes(taken=taken)).captured_at is None


@pytest.mark.parametrize("gps", [(0.0, 0.0), None])
def test_no_gps_fix_gives_no_point(tmp_path, gps):
    assert open_bytes(tmp_path, samples.jpeg_bytes(gps=gps)).gps is None


@pytest.mark.parametrize(
    "value",
    [("x", 1, 2), (IFDRational(12, 0), 0, 0), (12, 54), None, (1e309, 0, 0)],
    ids=["text", "zero-denominator", "two-parts", "missing", "infinite"],
)
def test_broken_gps_values_are_ignored(value):
    assert images._degrees(value, "N") is None


def test_broken_exif_never_fails_the_photo(tmp_path):
    good = samples.jpeg_bytes()
    start = good.index(b"Exif\x00\x00") + 6
    broken = good[:start] + b"II*\x00\xff\xff\xff\x7f" + good[start + 8 :]  # IFD offset nonsense

    still = open_bytes(tmp_path, broken)

    assert still.gps is None
    assert still.image.size == (1200, 900)


def test_orientation_is_applied_to_the_pixels(tmp_path):
    picture = Image.new("RGB", (300, 200), "red")
    picture.paste((0, 0, 255), (150, 0, 300, 200))  # left half red, right half blue
    data = samples.jpeg_bytes(picture, orientation=6)  # 6 = turn 90° clockwise to view

    still = open_bytes(tmp_path, data)

    assert (still.width, still.height) == (200, 300)
    assert still.image.size == (200, 300)
    top, bottom = still.image.getpixel((100, 40)), still.image.getpixel((100, 260))
    assert top[0] > 200 > top[2]  # red is now on top
    assert bottom[2] > 200 > bottom[0]


# --- Public copies: pixels and colour profile only ---------------------------------------------


@pytest.mark.parametrize("source_format", ["JPEG", "PNG", "WEBP"])
def test_public_copies_carry_no_metadata(tmp_path, source_format):
    exif = samples.camera_exif()
    if source_format == "JPEG":
        data = samples.jpeg_bytes(exif=exif)
    else:
        data = samples.image_bytes(samples.scene(), source_format, exif=exif.tobytes())
    still = open_bytes(tmp_path, data)
    assert still.gps is not None  # the camera data was there to strip

    for long_side in (rules.THUMB_LONG_SIDE, rules.DISPLAY_LONG_SIDE):
        copy = images.webp_copy(still, long_side=long_side, quality=80)

        assert set(webp_chunks(copy)) <= PIXEL_CHUNKS
        for secret in (b"Exif", b"GPS", b"TestCam", b"SN-123456", samples.SECRET_COMMENT):
            assert secret not in copy
        reopened = Image.open(io.BytesIO(copy))
        assert not reopened.getexif()
        assert not {"exif", "xmp", "comment"} & set(reopened.info)


def test_copies_shrink_but_never_grow(tmp_path):
    big = open_bytes(tmp_path, samples.jpeg_bytes(samples.scene((2400, 1800))))
    small = open_bytes(tmp_path, samples.jpeg_bytes(samples.scene((300, 200))))

    assert Image.open(io.BytesIO(images.webp_copy(big, long_side=480, quality=72))).size == (
        480,
        360,
    )
    display = images.webp_copy(big, long_side=1600, quality=80)
    assert Image.open(io.BytesIO(display)).size == (1600, 1200)
    assert Image.open(io.BytesIO(images.webp_copy(small, long_side=480, quality=72))).size == (
        300,
        200,
    )


def test_the_colour_profile_is_kept(tmp_path):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    data = samples.image_bytes(samples.scene(), "JPEG", icc_profile=profile)

    copy = images.webp_copy(open_bytes(tmp_path, data), long_side=480, quality=72)

    assert b"ICCP" in webp_chunks(copy)
    assert Image.open(io.BytesIO(copy)).info["icc_profile"] == profile


def test_a_transparent_png_becomes_white(tmp_path):
    data = samples.image_bytes(Image.new("RGBA", (40, 40), (255, 0, 0, 0)), "PNG")

    still = open_bytes(tmp_path, data)

    assert still.image.mode == "RGB"
    assert still.image.getpixel((5, 5)) == (255, 255, 255)


# --- Refused files ------------------------------------------------------------------------------


@pytest.mark.parametrize("image_format", ["GIF", "BMP", "TIFF"])
def test_other_picture_formats_are_refused(tmp_path, image_format):
    data = samples.image_bytes(samples.scene((60, 40)), image_format)

    assert rejected(tmp_path, data) == FailureCode.UNSUPPORTED_FORMAT


@pytest.mark.parametrize("data", [b"just some text", b"\x00\x00\x00\x18ftypmp42" + bytes(64)])
def test_files_that_are_not_pictures_are_refused(tmp_path, data):
    assert rejected(tmp_path, data) == FailureCode.UNSUPPORTED_FORMAT


def test_a_cut_off_jpeg_is_corrupt(tmp_path):
    data = samples.jpeg_bytes()

    assert rejected(tmp_path, data[: len(data) // 2]) == FailureCode.CORRUPT


def test_too_many_pixels_are_refused_before_decoding(tmp_path, monkeypatch):
    monkeypatch.setattr(rules, "MAX_OTHER_PIXELS", 1000)
    monkeypatch.setattr(rules, "MAX_JPEG_PIXELS", 1000)

    assert rejected(tmp_path, samples.image_bytes(samples.scene((40, 40)), "PNG")) == (
        FailureCode.TOO_MANY_PIXELS
    )
    assert rejected(tmp_path, samples.jpeg_bytes(samples.scene((40, 40)))) == (
        FailureCode.TOO_MANY_PIXELS
    )


def test_pillows_decompression_bomb_warning_is_a_refusal(tmp_path, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 5000)  # warns above 5000, fails above 10000

    data = samples.image_bytes(samples.scene((80, 80)), "PNG")  # 6400 pixels

    assert rejected(tmp_path, data) == FailureCode.TOO_MANY_PIXELS


# --- Quality signals ----------------------------------------------------------------------------


def test_sharp_and_blurry_photos_are_told_apart():
    sharp = images.analyse(samples.scene())
    blurry = images.analyse(samples.blurred(samples.scene(), 8))

    assert sharp.blur_score > rules.BLUR_MIN > blurry.blur_score


def test_dark_and_washed_out_photos_are_flagged():
    dark = images.analyse(samples.scene().point(lambda value: value // 6))
    bright = images.analyse(Image.new("RGB", (400, 300), (250, 250, 250)))

    assert "too_dark" in rules.quality_flags(
        blur_score=dark.blur_score, brightness=dark.brightness, short_side=900
    )
    assert "too_bright" in rules.quality_flags(
        blur_score=None, brightness=bright.brightness, short_side=900
    )
    assert rules.quality_flags(blur_score=None, brightness=None, short_side=300) == [
        "low_resolution"
    ]


def test_the_fast_laplacian_matches_an_exact_one():
    rng = random.Random(4)
    width, height = 64, 48
    grey = Image.new("L", (width, height))
    grey.putdata([rng.randrange(256) if rng.random() < 0.3 else 128 for _ in range(width * height)])
    pixels = grey.tobytes()

    def at(x, y):
        return pixels[y * width + x]

    exact = [
        at(x - 1, y) + at(x + 1, y) + at(x, y - 1) + at(x, y + 1) - 4 * at(x, y)
        for y in range(1, height - 1)
        for x in range(1, width - 1)
    ]
    mean = sum(exact) / len(exact)
    exact_variance = sum((value - mean) ** 2 for value in exact) / len(exact)

    assert images.laplacian_variance(grey) == pytest.approx(exact_variance, rel=0.05, abs=8)


@pytest.mark.parametrize("mode", ["L", "CMYK"])
def test_grey_and_cmyk_jpegs_become_rgb(tmp_path, mode):
    data = samples.image_bytes(samples.scene((120, 90)).convert(mode), "JPEG")

    assert open_bytes(tmp_path, data).image.mode == "RGB"


def test_a_tiny_picture_has_no_sharpness_score():
    assert images.laplacian_variance(Image.new("L", (2, 2))) == 0.0


def test_the_gps_reference_may_come_as_bytes():
    assert images._degrees((12.0, 30.0, 0.0), b"S\x00") == -12.5
