"""Sample media for Post a home in demo mode (ADR-0011 §4): on a laptop there is no home to
film, so "Demo: use a sample video" and "Demo: use a sample board photo" add drawn ones.

The walkthrough is drawn once (a few minutes on a laptop) and kept in our storage; seed_demo
queues it at the demo's first start, so a visitor rarely waits. The board is drawn on the spot, with
the tour home's own made-up number (apps/demo/tour.owner_number).
"""

from __future__ import annotations

import tempfile
from io import BytesIO
from pathlib import Path

from apps.core import storage
from apps.demo.render import HomeSpec, make_clip, render_home
from apps.demo.render.rooms import board_picture

WALKTHROUGH_KEY = "demo/samples/walkthrough-1.mp4"
WALKTHROUGH_SEED = 7001  # a drawn 2 BHK, semi-furnished, with a balcony
MAX_CLIP_BYTES = 50 * 1024 * 1024


def ensure_walkthrough() -> bool:
    """Draw the sample walkthrough into our storage unless it is there. True if drawn now."""
    if storage.object_size(WALKTHROUGH_KEY):
        return False
    with tempfile.TemporaryDirectory() as folder:
        drawn = render_home(
            HomeSpec(seed=WALKTHROUGH_SEED, bhk=2, furnishing="semi", with_clip=False),
            Path(folder),
        )
        data = make_clip(drawn.photos, Path(folder) / "walkthrough.mp4").read_bytes()
    storage.upload(WALKTHROUGH_KEY, data, content_type="video/mp4")
    return True


def drawn_since(when) -> bool:
    """Is the stored sample walkthrough from `when` or later?"""
    made = storage.object_modified(WALKTHROUGH_KEY)
    return made is not None and made >= when


def forget_walkthrough() -> None:
    """Delete the stored sample walkthrough: the next ensure_walkthrough() draws it again."""
    storage.delete([WALKTHROUGH_KEY])


def walkthrough() -> bytes:
    """The sample walkthrough's bytes (drawn first if it is not there yet)."""
    ensure_walkthrough()
    out = BytesIO()
    storage.download(WALKTHROUGH_KEY, out, max_bytes=MAX_CLIP_BYTES)
    return out.getvalue()


def board(number: str, *, seed: int) -> bytes:
    """A To-Let board on a gate with this (made-up) number, as a JPEG."""
    shown = f"{number[:5]} {number[5:]}"
    out = BytesIO()
    board_picture(shown, seed=seed).save(out, "JPEG", quality=86, optimize=True)
    return out.getvalue()
