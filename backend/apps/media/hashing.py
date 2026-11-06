"""Fingerprints of media (plan §9.4 "duplicate media").

- sha256: the exact bytes of the uploaded original. The same file uploaded twice gives the same
  value, so an exact copy across listings is easy to find.
- phash: a 64-bit perceptual hash of a picture (the DCT method of `imagehash.phash` 4.3.2;
  Session 006 compared 357 pictures: 354 identical bit for bit, and the 3 others were pure
  gradients whose coefficients exactly tie with the median, where both libraries' bits are
  floating-point noise; here a tie always gives 0, so the result is deterministic).
  Resizing, re-compressing or a small brightness change keeps it the same or close; a
  different picture gives a far one. Closeness = the number of differing bits (Hamming distance).

Pure Python + Pillow: no numpy/scipy (ADR-0004). No Django imports here.
"""

from __future__ import annotations

import hashlib
import math
from functools import cache

from PIL import Image

HASH_SIZE = 8  # 8 x 8 = 64 bits
_DCT_SIZE = HASH_SIZE * 4  # the picture is shrunk to 32 x 32 before the DCT
# Coefficients of real photos are in the hundreds or more; differences this small are rounding
# noise of an exact tie (symmetric, synthetic pictures), which then counts as "not above".
_TIE_TOLERANCE = 1e-6
_SIGN_BIT = 1 << 63
_TWO_TO_64 = 1 << 64


def new_sha256():
    """A streaming SHA-256 (feed it chunks while the file downloads)."""
    return hashlib.sha256()


@cache
def _cosines() -> tuple[tuple[float, ...], ...]:
    # DCT-II basis: cos(pi * k * (2n + 1) / (2N)) for the lowest HASH_SIZE frequencies k.
    n_size = _DCT_SIZE
    return tuple(
        tuple(math.cos(math.pi * k * (2 * n + 1) / (2 * n_size)) for n in range(n_size))
        for k in range(HASH_SIZE)
    )


def phash(image: Image.Image) -> int:
    """Return the 64-bit perceptual hash as an unsigned int (bit 63 = top-left coefficient).

    Steps: grey, shrink to 32 x 32 (Lanczos), 2-D DCT, keep the 8 x 8 lowest frequencies,
    one bit per coefficient: 1 if above their median.
    """
    small = image.convert("L").resize((_DCT_SIZE, _DCT_SIZE), Image.Resampling.LANCZOS)
    pixels = small.tobytes()  # one byte per pixel, row after row
    rows = [pixels[r * _DCT_SIZE : (r + 1) * _DCT_SIZE] for r in range(_DCT_SIZE)]
    cosines = _cosines()
    # Separable 2-D DCT: first along each row (horizontal frequency v), then down the columns
    # (vertical frequency u). The constant factors of scipy's unnormalised DCT are left out:
    # they scale every coefficient the same way, so the comparison with the median is unchanged.
    by_row = [
        [sum(p * c for p, c in zip(row, cosines[v], strict=True)) for v in range(HASH_SIZE)]
        for row in rows
    ]
    coefficients = [
        sum(by_row[m][v] * cosines[u][m] for m in range(_DCT_SIZE))
        for u in range(HASH_SIZE)
        for v in range(HASH_SIZE)
    ]
    threshold = _median(coefficients) + _TIE_TOLERANCE
    value = 0
    for coefficient in coefficients:
        value = (value << 1) | (coefficient > threshold)
    return value


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return (ordered[middle - 1] + ordered[middle]) / 2  # 64 values: the mean of the middle two


def hamming(a: int, b: int) -> int:
    """How many of the 64 bits differ (0 = the same picture)."""
    return ((a ^ b) % _TWO_TO_64).bit_count()


def to_signed(value: int) -> int:
    """Unsigned 64-bit hash -> the signed form PostgreSQL's bigint can store."""
    return value - _TWO_TO_64 if value & _SIGN_BIT else value


def to_unsigned(value: int) -> int:
    return value % _TWO_TO_64


def to_hex(value: int) -> str:
    """16 hex digits, the same text `str(imagehash.phash(...))` prints."""
    return f"{to_unsigned(value):016x}"
