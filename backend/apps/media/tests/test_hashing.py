"""Fingerprints (plan §9.4): pHash = imagehash's DCT method; Hamming distance; bigint storage."""

import io

import pytest
from PIL import Image

from apps.media import hashing
from apps.media.tests import samples


@pytest.mark.parametrize(
    ("picture", "expected"),
    [
        # Values printed by imagehash 4.3.2 (+ numpy 2.5.4, scipy 1.18.1) in Session 006.
        (lambda: samples.scene(), "cf89b3db8534c0c3"),
        (lambda: samples.scene((640, 480), seed=7), "a52552c69b4b1f3c"),
        (lambda: samples.blurred(samples.scene(seed=3), 4), "bf9f9092e861d864"),
    ],
    ids=["scene", "small-scene", "blurred-scene"],
)
def test_phash_equals_imagehash(picture, expected):
    assert hashing.to_hex(hashing.phash(picture())) == expected


def test_a_resized_recompressed_copy_keeps_the_same_hash():
    original = samples.scene()
    smaller = original.resize((400, 300))
    buffer = io.BytesIO()
    smaller.save(buffer, "JPEG", quality=60)
    copy = Image.open(io.BytesIO(buffer.getvalue()))

    assert hashing.hamming(hashing.phash(original), hashing.phash(copy)) <= 2


def test_different_pictures_are_far_apart():
    first, second = samples.scene(seed=1), samples.scene(seed=2)

    assert hashing.hamming(hashing.phash(first), hashing.phash(second)) > 10


def test_exact_ties_give_a_deterministic_hash():
    # A flat picture: every coefficient but the first is (almost exactly) zero = the median.
    flat = Image.new("RGB", (64, 64), (120, 120, 120))

    assert hashing.phash(flat) == 1 << 63


@pytest.mark.parametrize("value", [0, 1, (1 << 63) - 1, 1 << 63, (1 << 64) - 1])
def test_signed_storage_round_trip(value):
    stored = hashing.to_signed(value)

    assert -(1 << 63) <= stored < (1 << 63)  # fits PostgreSQL's bigint
    assert hashing.to_unsigned(stored) == value


def test_hamming_works_on_the_signed_form_too():
    a, b = (1 << 64) - 1, 0  # all bits differ

    assert hashing.hamming(a, b) == 64
    assert hashing.hamming(hashing.to_signed(a), hashing.to_signed(b)) == 64
    assert hashing.to_hex(hashing.to_signed(a)) == "ffffffffffffffff"
