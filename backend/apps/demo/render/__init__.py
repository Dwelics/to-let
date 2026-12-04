"""Drawn pictures and walkthrough videos of the demo homes (ADR-0010 D-57).

Original drawings made here with Pillow, never photos of real homes (D-51), each with a DEMO
badge. Deterministic: the same seed draws the same home.

    render_home(HomeSpec(seed=7, bhk=2, furnishing="semi"), out_dir)
      -> RenderedHome(photos=[...JPEGs], kinds=["building", "living", ...], clip=...MP4 or None)
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from PIL import Image

from apps.demo.render.canvas import badge_height, demo_badge
from apps.demo.render.rooms import FURNISHING, KINDS, draw

__all__ = [
    "FURNISHING",
    "KINDS",
    "HomeSpec",
    "RenderedHome",
    "draw_room",
    "make_clip",
    "render_home",
]

PHOTO_SIZE = (1600, 1200)
CLIP_SIZE = (720, 1280)
# Where a clip's DEMO mark sits, as parts of the width and the height (D-67): below Watch's top
# bar (the filter and the buttons over the video's top ~12 %) and inside the middle part every
# phone shows (Watch fills the screen, so a narrow phone cuts up to ~9 % off each side).
CLIP_BADGE_AT = (0.1, 0.15)
SECONDS_PER_ROOM = 3.2
CROSSFADE = 0.6
CLIP_FPS = 25


def draw_room(
    kind: str, *, seed: int, furnishing: str = "semi", size: tuple[int, int] = PHOTO_SIZE
) -> Image.Image:
    """One room's picture (or the building's), with the DEMO badge."""
    return draw(kind, seed=seed, furnishing=furnishing, size=size)


@dataclass(frozen=True)
class HomeSpec:
    seed: int
    bhk: int = 2
    furnishing: str = "semi"  # "unfurnished", "semi" or "full"
    with_clip: bool = True
    balcony: bool = True


@dataclass
class RenderedHome:
    photos: list[Path] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)  # each photo's room kind
    clip: Path | None = None


def rooms_for(spec: HomeSpec) -> list[str]:
    """The pictures a home gets, in the order a seeker sees them."""
    rooms = ["living", "building", "kitchen", "bedroom"]
    if spec.bhk >= 2:
        rooms.append("bedroom")
    rooms.append("bathroom")
    if spec.balcony:
        rooms.append("balcony")
    return rooms


def render_home(spec: HomeSpec, out_dir: Path) -> RenderedHome:
    """Draw a home's photos (JPEG) and, if asked, its vertical walkthrough clip (MP4)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    done = RenderedHome()
    for i, kind in enumerate(rooms_for(spec)):
        # Two bedrooms of one home differ: the second gets its own seed.
        picture = draw_room(
            kind,
            seed=spec.seed * 10 + i if kind == "bedroom" and i > 3 else spec.seed,
            furnishing=spec.furnishing,
        )
        path = out_dir / f"{i + 1:02d}-{kind}.jpg"
        picture.save(path, "JPEG", quality=86, optimize=True, progressive=True)
        done.photos.append(path)
        done.kinds.append(kind)
    if spec.with_clip:
        done.clip = make_clip(done.photos, out_dir / "walkthrough.mp4")
    return done


def make_clip(photos: list[Path], out: Path, *, seconds: float = SECONDS_PER_ROOM) -> Path:
    """A vertical walkthrough: a 9:16 window panning slowly across each picture, soft
    crossfades. H.264 + faststart, no sound (the project's own clip rules: apps/media/rules.py)."""
    if not photos:
        raise ValueError("no photos")
    work = Path(tempfile.mkdtemp(prefix="demo-clip-"))
    try:
        parts = []
        for i, photo in enumerate(photos):
            part = work / f"part{i:02d}.mp4"
            _pan(photo, part, seconds, toward_right=i % 2 == 0)
            parts.append(part)
        badge = work / "badge.png"
        demo_badge(badge_height(CLIP_SIZE)).save(badge)
        _join(parts, out, seconds, badge)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out


def _pan(photo: Path, out: Path, seconds: float, *, toward_right: bool) -> None:
    """One picture as a few seconds of vertical video: a 9:16 window sliding slowly across it."""
    w, h = CLIP_SIZE
    tall = int(h * 1.1) // 2 * 2
    a, b = (0.2, 0.7) if toward_right else (0.7, 0.2)
    vf = (
        f"scale=-2:{tall},"
        f"crop=w=trunc(ih*9/16/2)*2:h=ih:x='(iw-ow)*({a}+({b - a})*t/{seconds})':y=0,"
        f"scale={w}:{h},format=yuv420p"
    )
    # A fixed program found by shutil.which, no shell; the only outside values are our own
    # temporary files.
    subprocess.run(  # noqa: S603
        [
            _ffmpeg(),
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-framerate",
            str(CLIP_FPS),
            "-t",
            f"{seconds:.2f}",
            "-i",
            str(photo),
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-threads",
            "2",  # small servers (and a full Docker): a few threads, little memory
            "-preset",
            "veryfast",
            "-crf",
            "22",
            str(out),
        ],
        check=True,
        timeout=300,
    )


def clip_badge_xy(size: tuple[int, int] = CLIP_SIZE) -> tuple[int, int]:
    """The top-left corner of a clip's DEMO mark, in pixels."""
    return round(size[0] * CLIP_BADGE_AT[0]), round(size[1] * CLIP_BADGE_AT[1])


def _join(parts: list[Path], out: Path, seconds: float, badge: Path) -> None:
    """The parts one after another with crossfades, and the DEMO badge on every frame."""
    inputs: list[str] = []
    for part in parts:
        inputs += ["-i", str(part)]
    inputs += ["-i", str(badge)]
    chain, last = [], "[0:v]"
    for i in range(1, len(parts)):
        offset = i * (seconds - CROSSFADE)
        label = f"[x{i}]"
        chain.append(
            f"{last}[{i}:v]xfade=transition=fade:duration={CROSSFADE}:offset={offset:.2f}{label}"
        )
        last = label
    x, y = clip_badge_xy()
    chain.append(f"{last}[{len(parts)}:v]overlay={x}:{y}[v]")
    last = "[v]"
    # A fixed program found by shutil.which, no shell; the only outside values are our own
    # temporary files.
    subprocess.run(  # noqa: S603
        [
            _ffmpeg(),
            "-y",
            "-v",
            "error",
            *inputs,
            "-filter_complex",
            ";".join(chain),
            "-map",
            last,
            "-c:v",
            "libx264",
            "-threads",
            "2",  # small servers (and a full Docker): a few threads, little memory
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-maxrate",
            "2500k",
            "-bufsize",
            "5000k",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(out),
        ],
        check=True,
        timeout=600,
    )


@cache
def _ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path is None:
        raise RuntimeError("ffmpeg is not installed (it comes with the Docker image).")
    return path
