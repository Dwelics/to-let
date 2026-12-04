"""The demo homes' drawings and walkthrough clips (ADR-0010 D-57)."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from PIL import ImageChops, ImageStat

from apps.demo.render import (
    CLIP_SIZE,
    KINDS,
    HomeSpec,
    clip_badge_xy,
    draw_room,
    make_clip,
    render_home,
)
from apps.demo.render.canvas import badge_box

SMALL = (400, 300)


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_of_room_draws_at_the_size_asked(kind):
    picture = draw_room(kind, seed=3, furnishing="full", size=SMALL)

    assert picture.size == SMALL
    assert picture.mode == "RGB"
    # A real drawing, not a blank: many different colours.
    assert len(picture.getcolors(maxcolors=100_000) or []) > 500


def test_the_same_seed_draws_the_same_picture_and_another_seed_another():
    first = draw_room("living", seed=5, furnishing="semi", size=SMALL)
    again = draw_room("living", seed=5, furnishing="semi", size=SMALL)
    other = draw_room("living", seed=6, furnishing="semi", size=SMALL)

    assert ImageChops.difference(first, again).getbbox() is None
    assert ImageChops.difference(first, other).getbbox() is not None


def test_furnishing_changes_what_is_in_the_room():
    empty = draw_room("bedroom", seed=2, furnishing="unfurnished", size=SMALL)
    full = draw_room("bedroom", seed=2, furnishing="full", size=SMALL)

    assert ImageChops.difference(empty, full).getbbox() is not None


def test_every_picture_carries_the_demo_badge():
    picture = draw_room("kitchen", seed=4, size=SMALL)
    x0, y0, x1, y1 = badge_box(SMALL)
    badge = picture.crop((x0, y0, x1, y1))

    # The dark pill with light letters: dark on average, with bright pixels in it.
    assert ImageStat.Stat(badge.convert("L")).mean[0] < 110
    assert badge.convert("L").getextrema()[1] > 200


def test_unknown_kinds_and_furnishings_are_refused():
    with pytest.raises(ValueError, match="kind"):
        draw_room("garage", seed=1, size=SMALL)
    with pytest.raises(ValueError, match="furnishing"):
        draw_room("living", seed=1, furnishing="luxury", size=SMALL)


def test_a_home_gets_its_photos_in_order(tmp_path):
    done = render_home(HomeSpec(seed=8, bhk=2, furnishing="full", with_clip=False), tmp_path)

    assert done.kinds == [
        "living",
        "building",
        "kitchen",
        "bedroom",
        "bedroom",
        "bathroom",
        "balcony",
    ]
    assert [p.suffix for p in done.photos] == [".jpg"] * 7
    assert all(p.stat().st_size > 20_000 for p in done.photos)
    assert done.clip is None


def test_the_walkthrough_is_a_vertical_h264_clip_with_no_sound(tmp_path):
    photos = []
    for i, kind in enumerate(("living", "kitchen")):
        path = tmp_path / f"{i}.jpg"
        draw_room(kind, seed=1, size=(800, 600)).save(path, quality=80)
        photos.append(path)

    clip = make_clip(photos, tmp_path / "clip.mp4", seconds=1.5)

    probe = json.loads(
        subprocess.run(
            [
                shutil.which("ffprobe"),
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name,width,height",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(clip),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    streams = probe["streams"]
    assert [s["codec_type"] for s in streams] == ["video"]  # no sound
    assert (streams[0]["codec_name"], streams[0]["width"], streams[0]["height"]) == (
        "h264",
        720,
        1280,
    )
    assert 2.0 < float(probe["format"]["duration"]) < 3.0  # 2 x 1.5 s minus the crossfade


def test_a_clips_demo_mark_sits_below_watchs_top_bar_and_inside_every_phone():
    x, y = clip_badge_xy()
    width, height = CLIP_SIZE

    assert y / height >= 0.13  # Watch's filter and buttons cover the video's top ~12 %
    assert x / width >= 0.09  # a narrow phone cuts up to ~9 % off each side (cover)
    assert (x, y) == (72, 192)
