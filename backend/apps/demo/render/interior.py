"""The room itself: walls, floor, ceiling, windows (with the view outside and the light they throw
on the floor), doors, switches, the ceiling fan and lights. Furniture is in furniture.py; each
kind of room is put together in rooms.py.

A room is a box: x from 0 (left wall) to `width`, z from 0 (where the camera stands) to `depth`
(the back wall), y from 0 (floor) to `height` (ceiling).
"""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFilter

from apps.demo.render.canvas import (
    RGB,
    Point,
    clamp,
    darken,
    hex_rgb,
    lighten,
    mix,
    rounded,
    shade,
)
from apps.demo.render.palette import LEAF, LEAF_DARK, LEAF_LIGHT
from apps.demo.render.scene import Painter, Scene, Vec3, normalised

WALLS = ("back", "left", "right")
SUN_DIRECTIONS: dict[str, Vec3] = {
    "left": (1.0, -0.78, 0.38),  # through a window in the left wall
    "right": (-1.0, -0.78, 0.38),
    "back": (0.28, -0.72, -1.0),  # through a window in the back wall, toward the camera
}
SUNLIGHT: RGB = (255, 246, 222)
SHADOW_INK: RGB = (52, 40, 30)


@dataclass(frozen=True)
class Room:
    width: float
    depth: float
    height: float


@dataclass(frozen=True)
class Opening:
    """A window or a door in a wall. `start` and `width` run along the wall: x on the back wall,
    z on the side walls."""

    wall: str
    start: float
    width: float
    bottom: float
    height: float

    @property
    def end(self) -> float:
        return self.start + self.width

    @property
    def top(self) -> float:
        return self.bottom + self.height

    @property
    def middle(self) -> float:
        return self.start + self.width / 2


class Wall:
    """Points on one wall: `s` along it, `y` up, `out` metres behind its face (into the wall;
    negative = in front of it, in the room)."""

    def __init__(self, room: Room, name: str) -> None:
        self.room, self.name = room, name

    def at(self, s: float, y: float, out: float = 0.0) -> Vec3:
        if self.name == "back":
            return (s, y, self.room.depth + out)
        if self.name == "left":
            return (-out, y, s)
        return (self.room.width + out, y, s)

    @property
    def normal(self) -> Vec3:
        """Pointing into the room."""
        return {"back": (0, 0, -1), "left": (1, 0, 0), "right": (-1, 0, 0)}[self.name]

    @property
    def length(self) -> float:
        return self.room.width if self.name == "back" else self.room.depth

    def rect(self, s0: float, s1: float, y0: float, y1: float, out: float = 0.0) -> list[Vec3]:
        return [self.at(s0, y0, out), self.at(s1, y0, out), self.at(s1, y1, out),
                self.at(s0, y1, out)]  # fmt: skip

    def picture(self, s0: float, s1: float, y0: float, y1: float, out: float = 0.0) -> list[Vec3]:
        """The corners top-left, top-right, bottom-right, bottom-left as seen from inside the
        room facing this wall (for laying a picture on it)."""
        left, right = (s1, s0) if self.name == "right" else (s0, s1)
        return [self.at(left, y1, out), self.at(right, y1, out), self.at(right, y0, out),
                self.at(left, y0, out)]  # fmt: skip

    def box(self, s0: float, s1: float, y0: float, y1: float, front: float) -> tuple[Vec3, Vec3]:
        """A box standing out `front` metres from the wall (shelves, cabinets, a TV)."""
        a = self.at(s0, y0, 0.0)
        b = self.at(s1, y1, -front)
        return a, b


# --- Surfaces ----------------------------------------------------------------------------------


def surfaces(room: Room) -> dict[str, list[Vec3]]:
    w, d, h = room.width, room.depth, room.height
    return {
        "floor": [(0, 0, 0), (w, 0, 0), (w, 0, d), (0, 0, d)],
        "ceiling": [(0, h, 0), (w, h, 0), (w, h, d), (0, h, d)],
        "back": [(0, 0, d), (w, 0, d), (w, h, d), (0, h, d)],
        "left": [(0, 0, 0), (0, 0, d), (0, h, d), (0, h, 0)],
        "right": [(w, 0, 0), (w, 0, d), (w, h, d), (w, h, 0)],
    }


def draw_walls(p: Painter, room: Room, colours: dict[str, RGB], ceiling: RGB, sun: str) -> None:
    """Ceiling and walls, lit from the window's side: the wall with the window is the darkest,
    the walls facing it the brightest, and the light fades away from the window."""
    flat = {name: p.camera.flat(points) for name, points in surfaces(room).items()}
    w, d, h = room.width, room.depth, room.height
    proj = p.camera.project
    # Ceiling: brighter toward the window.
    toward = {"left": (0, h, d / 2), "right": (w, h, d / 2), "back": (w / 2, h, d)}[sun]
    away = {"left": (w, h, d / 2), "right": (0, h, d / 2), "back": (w / 2, h, 0.6)}[sun]
    p.canvas.gradient(
        flat["ceiling"],
        proj(toward),
        proj(away),
        [(0, shade(ceiling, 0.98)), (1, shade(ceiling, 0.9))],
    )
    for name in WALLS:
        colour = colours[name]
        if name == sun:  # the window wall: in its own shade
            levels = (0.86, 0.9)
        elif name == "back" or sun == "back":
            levels = (1.0, 0.93)
        else:  # the wall facing the window
            levels = (1.02, 0.97)
        if name == "back":
            near = {"left": (0, h / 2, d), "right": (w, h / 2, d)}.get(sun, (w / 2, h / 2, d))
            far = {"left": (w, h / 2, d), "right": (0, h / 2, d)}.get(sun, (0, h / 2, d))
        else:
            x = 0 if name == "left" else w
            near, far = (x, h / 2, d), (x, h / 2, 0.5)
            if sun == "back":
                levels = (1.0, 0.95)
            elif name != sun:
                near, far = (x, h / 2, 0.5), (x, h / 2, d)
        p.canvas.gradient(
            flat[name], proj(near), proj(far),
            [(0, shade(colour, levels[0])), (1, shade(colour, levels[1]))],
        )  # fmt: skip


def draw_floor_tiles(
    p: Painter,
    room: Room,
    colour: RGB,
    *,
    rng: random.Random,
    size: float = 0.6,
    grout: RGB | None = None,
    gloss: bool = True,
    z_from: float = 0.0,
) -> None:
    """Square vitrified tiles, each a touch different, with thin grout lines in perspective."""
    w, d = room.width, room.depth
    grout = grout or shade(colour, 0.86)
    p.poly([(0, 0, z_from), (w, 0, z_from), (w, 0, d), (0, 0, d)], colour)
    offset_x = rng.uniform(0, size)
    offset_z = rng.uniform(0, size)
    xs = _cuts(0, w, size, offset_x)
    zs = _cuts(z_from, d, size, offset_z)
    for x0, x1 in itertools.pairwise(xs):
        for z0, z1 in itertools.pairwise(zs):
            tone = shade(colour, 1 + rng.uniform(-0.025, 0.025))
            p.poly([(x0, 0, z0), (x1, 0, z0), (x1, 0, z1), (x0, 0, z1)], tone)
    line = 0.006
    for x in xs[1:-1]:
        p.poly([(x - line / 2, 0, z_from), (x + line / 2, 0, z_from), (x + line / 2, 0, d),
                (x - line / 2, 0, d)], grout)  # fmt: skip
    for z in zs[1:-1]:
        p.poly([(0, 0, z - line / 2), (w, 0, z - line / 2), (w, 0, z + line / 2),
                (0, 0, z + line / 2)], grout)  # fmt: skip
    if gloss:  # a faint sheen down the middle of a polished floor
        p.soft_rect(
            [(w * 0.3, 0, d * 0.35), (w * 0.7, 0, d * 0.35), (w * 0.7, 0, d), (w * 0.3, 0, d)],
            (255, 255, 255),
            blur_m=0.5,
            opacity=0.12,
        )


def draw_floor_wood(
    p: Painter, room: Room, colour: RGB, *, rng: random.Random, plank: float = 0.19
) -> None:
    """Laminate planks running away from the camera, boards of different lengths and tones."""
    w, d = room.width, room.depth
    gap = shade(colour, 0.72)
    p.poly([(0, 0, 0), (w, 0, 0), (w, 0, d), (0, 0, d)], gap)
    x = -rng.uniform(0, plank)
    tones = [shade(colour, f) for f in (0.92, 0.96, 1.0, 1.03, 1.06)]
    while x < w:
        x0, x1 = max(0.0, x), min(w, x + plank)
        z = -rng.uniform(0, 1.6)
        while z < d:
            length = rng.uniform(1.1, 2.1)
            z0, z1 = max(0.0, z), min(d, z + length)
            tone = rng.choice(tones)
            p.poly([(x0 + 0.002, 0, z0 + 0.003), (x1 - 0.002, 0, z0 + 0.003),
                    (x1 - 0.002, 0, z1 - 0.003), (x0 + 0.002, 0, z1 - 0.003)], tone)  # fmt: skip
            # A soft grain streak along the board.
            gx = x0 + (x1 - x0) * rng.uniform(0.25, 0.75)
            streak = shade(tone, 0.97)
            p.poly([(gx - 0.012, 0, z0 + 0.05), (gx + 0.012, 0, z0 + 0.05),
                    (gx + 0.008, 0, z1 - 0.05), (gx - 0.008, 0, z1 - 0.05)], streak)  # fmt: skip
            z += length
        x += plank
    p.soft_rect(
        [(w * 0.25, 0, d * 0.4), (w * 0.75, 0, d * 0.4), (w * 0.75, 0, d), (w * 0.25, 0, d)],
        (255, 250, 240),
        blur_m=0.5,
        opacity=0.1,
    )


def draw_skirting(p: Painter, room: Room, colour: RGB, height: float = 0.08) -> None:
    w, d = room.width, room.depth
    t = 0.012
    for wall in WALLS:
        face = Wall(room, wall)
        p.poly(face.rect(0, face.length, 0, height, -t), p.lit(colour, face.normal))
        top = [face.at(0, height, -t), face.at(face.length, height, -t),
               face.at(face.length, height, 0), face.at(0, height, 0)]  # fmt: skip
        p.poly(top, shade(colour, 1.08))
    del w, d


def draw_wall_tiles(
    p: Painter,
    room: Room,
    wall: str,
    colour: RGB,
    *,
    s0: float,
    s1: float,
    y0: float,
    y1: float,
    tile: tuple[float, float] = (0.3, 0.6),
    rng: random.Random,
    grout: RGB | None = None,
    band: tuple[float, RGB] | None = None,
) -> None:
    """Wall tiles (kitchens, bathrooms) in a grid; `band` = a line of feature tiles at a height."""
    face = Wall(room, wall)
    grout = grout or shade(colour, 0.84)
    lit = p.lit(colour, face.normal)
    p.poly(face.rect(s0, s1, y0, y1, -0.004), shade(grout, p.light.factor(face.normal)))
    tw, th = tile
    for ya, yb in itertools.pairwise(_cuts(y0, y1, th, 0)):
        cuts = _cuts(s0, s1, tw, 0)
        for sa, sb in itertools.pairwise(cuts):
            tone = shade(lit, 1 + rng.uniform(-0.02, 0.02))
            if band is not None and ya <= band[0] < yb:
                tone = p.lit(band[1], face.normal)
            p.poly(face.rect(sa + 0.003, sb - 0.003, ya + 0.003, yb - 0.003, -0.006), tone)
    # The top edge of the tiling.
    p.poly(face.rect(s0, s1, y1 - 0.01, y1 + 0.004, -0.008), shade(lit, 0.9))


def _cuts(start: float, end: float, step: float, offset: float) -> list[float]:
    """start, then every `step` (shifted by offset), then end."""
    cuts = [start]
    value = start + (offset % step or step)
    while value < end - 1e-6:
        cuts.append(value)
        value += step
    cuts.append(end)
    return cuts


def draw_room_edges(p: Painter, room: Room, *, opacity: float = 0.16) -> None:
    """Soft shade where walls meet the floor, the ceiling and each other."""
    w, d, h = room.width, room.depth, room.height
    proj = p.camera.project
    blur = p.px(0.09, (w / 2, h / 2, d))
    lines = []
    for a, b in (
        ((0, 0, d), (w, 0, d)),
        ((0, h, d), (w, h, d)),
        ((0, 0, d), (0, h, d)),
        ((w, 0, d), (w, h, d)),
    ):
        lines.append(([proj(a), proj(b)], blur * 0.9))
    for a, b in (((0, 0, 0.6), (0, 0, d)), ((w, 0, 0.6), (w, 0, d)),
                 ((0, h, 0.6), (0, h, d)), ((w, h, 0.6), (w, h, d))):  # fmt: skip
        lines.append(([proj(a), proj(b)], blur * 0.9))
    p.canvas.soft([], SHADOW_INK, blur=blur, opacity=opacity, lines=lines)


def vignette(p: Painter, strength: float = 0.16) -> None:
    """Corners a little darker, like a photograph."""
    c = p.canvas
    w, h = c.width, c.height
    rim = (40, 34, 30)
    for start, end in (((0, 0), (w * 0.22, h * 0.25)), ((w, 0), (w * 0.78, h * 0.25)),
                       ((0, h), (w * 0.22, h * 0.75)), ((w, h), (w * 0.78, h * 0.75))):  # fmt: skip
        corner = [(start[0], start[1]), (end[0] * 2 - start[0], start[1]),
                  (start[0], end[1] * 2 - start[1])]  # fmt: skip
        c.overlay(corner, start, end, rim, (strength, 0.0))


# --- Windows -----------------------------------------------------------------------------------


def outside_view(rng: random.Random, size: tuple[int, int] = (480, 400)) -> Image.Image:
    """What a window shows: a bright sky, hazy buildings and trees (slightly overexposed, as a
    camera sees a window from inside)."""
    width, height = size
    sky_top, sky_low = (166, 200, 228), (226, 236, 238)
    column = bytearray()
    for y in range(height):
        column.extend(mix(sky_top, sky_low, min(1.0, y / (height * 0.75))))
    view = Image.frombytes("RGB", (1, height), bytes(column)).resize((width, height))
    draw = ImageDraw.Draw(view)
    # A few soft clouds.
    for _ in range(rng.randint(1, 3)):
        cx, cy = rng.uniform(0, width), rng.uniform(height * 0.08, height * 0.35)
        for _ in range(5):
            rx, ry = rng.uniform(30, 70), rng.uniform(12, 22)
            ox, oy = rng.uniform(-50, 50), rng.uniform(-8, 8)
            draw.ellipse((cx + ox - rx, cy + oy - ry, cx + ox + rx, cy + oy + ry),
                         fill=(240, 244, 246))  # fmt: skip
    # Buildings across the road: pale blocks with rows of windows.
    paints = [(226, 214, 196), (214, 222, 214), (232, 222, 206), (205, 214, 222), (236, 228, 214)]
    x = rng.uniform(-80, 0)
    while x < width:
        bw = rng.uniform(90, 170)
        top = height * rng.uniform(0.38, 0.62)
        paint = mix(rng.choice(paints), sky_low, 0.25)
        draw.rectangle((x, top, x + bw, height), fill=paint)
        draw.rectangle((x, top, x + bw, top + 6), fill=shade(paint, 0.9))
        window = shade(paint, 0.78)
        for wy in range(int(top + 22), height, 46):
            for wx in range(int(x + 14), int(x + bw - 20), 38):
                draw.rectangle((wx, wy, wx + 20, wy + 18), fill=window)
        if rng.random() < 0.6:  # a black water tank on the roof
            tx = x + rng.uniform(10, bw - 40)
            draw.rounded_rectangle((tx, top - 26, tx + 30, top), radius=6, fill=(70, 72, 74))
        x += bw + rng.uniform(4, 30)
    # Trees in front.
    greens = [
        mix(LEAF, sky_low, 0.15),
        mix(LEAF_LIGHT, sky_low, 0.15),
        mix(LEAF_DARK, sky_low, 0.2),
    ]
    for side in (rng.uniform(-0.1, 0.35), rng.uniform(0.65, 1.1)):
        if rng.random() < 0.25:
            continue
        cx = width * side
        base = height * rng.uniform(0.55, 0.75)
        for _ in range(26):
            rx = rng.uniform(26, 60)
            ox, oy = rng.gauss(0, 60), rng.gauss(0, 40)
            draw.ellipse((cx + ox - rx, base + oy - rx, cx + ox + rx, base + oy + rx),
                         fill=rng.choice(greens))  # fmt: skip
        draw.rectangle((cx - 6, base + 30, cx + 6, height), fill=(110, 96, 80))
    view = view.filter(ImageFilter.GaussianBlur(1.2))
    return Image.blend(view, Image.new("RGB", size, (252, 252, 248)), 0.2)


@dataclass(frozen=True)
class WindowStyle:
    frame: RGB = (240, 238, 232)
    grill: RGB | None = (64, 66, 70)
    sill: RGB = (196, 190, 182)
    panes: int = 2
    transom: bool = False


def draw_window(
    p: Painter,
    room: Room,
    opening: Opening,
    wall_colour: RGB,
    style: WindowStyle,
    *,
    rng: random.Random,
) -> None:
    face = Wall(room, opening.wall)
    s0, s1, y0, y1 = opening.start, opening.end, opening.bottom, opening.top
    depth = 0.16  # the glass sits this far into the wall
    proj = p.camera.project
    # 1. The view outside.
    quad = [proj(c) for c in face.picture(s0, s1, y0, y1, depth)]
    p.canvas.texture(quad, outside_view(rng))
    # 2. The frame and its bars, on the glass.
    bar = 0.05
    frame = shade(style.frame, p.light.factor(face.normal) + 0.08)
    glass = depth - 0.01
    for a, b, c, d in (
        (s0, s1, y1 - bar, y1),
        (s0, s1, y0, y0 + bar),
        (s0, s0 + bar, y0, y1),
        (s1 - bar, s1, y0, y1),
    ):
        p.poly(face.rect(a, b, c, d, glass), frame)
    for i in range(1, style.panes):
        s = s0 + (s1 - s0) * i / style.panes
        p.poly(face.rect(s - bar * 0.7, s + bar * 0.7, y0, y1, glass), frame)
    if style.transom:
        t = y1 - (y1 - y0) * 0.28
        p.poly(face.rect(s0, s1, t - bar * 0.6, t + bar * 0.6, glass), frame)
    # 3. The sides of the opening (the wall's thickness), where the camera can see them.
    reveal = shade(wall_colour, 0.92)
    sides = [
        (s0, "start"), (s1, "end"),
    ]  # fmt: skip
    for s, which in sides:
        normal_sign = 1 if which == "start" else -1
        quad3 = [face.at(s, y0, 0), face.at(s, y0, depth), face.at(s, y1, depth), face.at(s, y1, 0)]
        normal = _along(face, normal_sign)
        if p.visible(normal, quad3[0]):
            p.poly(quad3, p.lit(reveal, normal))
    head = [face.at(s0, y1, 0), face.at(s1, y1, 0), face.at(s1, y1, depth), face.at(s0, y1, depth)]
    if p.visible((0, -1, 0), head[0]):
        p.poly(head, shade(reveal, 0.8))
    sill = [face.at(s0, y0, 0), face.at(s1, y0, 0), face.at(s1, y0, depth), face.at(s0, y0, depth)]
    if p.visible((0, 1, 0), sill[0]):
        p.poly(sill, shade(style.sill, 1.04))
    # 4. The grill (thin bars in front of the glass), very much a Bengaluru window.
    if style.grill is not None:
        grill = p.lit(style.grill, face.normal)
        bars = max(3, round((s1 - s0) / 0.13))
        for i in range(1, bars):
            s = s0 + (s1 - s0) * i / bars
            p.poly(face.rect(s - 0.007, s + 0.007, y0, y1, 0.05), grill)
        for y in (y0 + (y1 - y0) * 0.33, y0 + (y1 - y0) * 0.66):
            p.poly(face.rect(s0, s1, y - 0.012, y + 0.012, 0.05), grill)
    # 5. A stone sill standing out a little into the room.
    lo, hi = face.box(s0 - 0.05, s1 + 0.05, y0 - 0.03, y0, 0.05)
    p.box(lo, hi, style.sill, edges=False)


def _along(face: Wall, sign: int) -> Vec3:
    """A normal pointing along the wall (+s if sign > 0)."""
    if face.name == "back":
        return (sign, 0, 0)
    return (0, 0, sign)


def light_patches(
    p: Painter, room: Room, opening: Opening, panes: int, *, strength: float = 0.34
) -> None:
    """Sunlight through the window on the floor: one bright, soft patch per pane."""
    face = Wall(room, opening.wall)
    lx, ly, lz = normalised(SUN_DIRECTIONS[opening.wall])
    polygons = []
    gap = 0.05
    for i in range(panes):
        a = opening.start + opening.width * i / panes + gap
        b = opening.start + opening.width * (i + 1) / panes - gap
        corners = [face.at(a, opening.bottom + 0.06), face.at(b, opening.bottom + 0.06),
                   face.at(b, opening.top - 0.06), face.at(a, opening.top - 0.06)]  # fmt: skip
        on_floor = []
        for x, y, z in corners:
            t = y / -ly
            on_floor.append((x + lx * t, z + lz * t))
        clipped = _clip_rect(on_floor, 0.02, 0.02, room.width - 0.02, room.depth - 0.02)
        if len(clipped) >= 3:
            polygons.append(p.camera.flat([(x, 0.002, z) for x, z in clipped]))
    if polygons:
        blur = p.px(0.06, (room.width / 2, 0, room.depth / 2))
        p.canvas.soft(polygons, SUNLIGHT, blur=blur, opacity=strength)


def window_glow(p: Painter, room: Room, opening: Opening, *, strength: float = 0.18) -> None:
    """Daylight spilling on the wall around the window."""
    face = Wall(room, opening.wall)
    centre = face.at(opening.middle, (opening.bottom + opening.top) / 2, -0.01)
    c = p.camera.project(centre)
    corners = [p.camera.project(pt) for pt in face.rect(opening.start, opening.end,
                                                        opening.bottom, opening.top)]  # fmt: skip
    rx = max(abs(x - c[0]) for x, _ in corners) * 1.7
    ry = max(abs(y - c[1]) for _, y in corners) * 1.4
    p.canvas.soft([], (255, 252, 240), blur=rx * 0.45, opacity=strength, ellipses=[(c, rx, ry)])


def _clip_rect(
    points: list[tuple[float, float]], x0: float, z0: float, x1: float, z1: float
) -> list[tuple[float, float]]:
    """Sutherland-Hodgman: the part of a polygon (on the floor) inside a rectangle."""

    def clip(pts, inside, cut):
        result = []
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            if inside(a):
                result.append(a)
            if inside(a) != inside(b):
                result.append(cut(a, b))
        return result

    def at_x(x):
        return lambda a, b: (x, a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]))

    def at_z(z):
        return lambda a, b: (a[0] + (b[0] - a[0]) * (z - a[1]) / (b[1] - a[1]), z)

    pts = points
    for inside, cut in (
        (lambda q: q[0] >= x0, at_x(x0)),
        (lambda q: q[0] <= x1, at_x(x1)),
        (lambda q: q[1] >= z0, at_z(z0)),
        (lambda q: q[1] <= z1, at_z(z1)),
    ):
        if not pts:
            break
        pts = clip(pts, inside, cut)
    return pts


def curtains(
    scene: Scene,
    room: Room,
    opening: Opening,
    colour: RGB,
    *,
    sheer: bool = False,
    open_share: float = 0.32,
) -> None:
    """Two curtain panels pulled to the sides of a window, on a rod above it."""
    face = Wall(room, opening.wall)
    top = min(room.height - 0.12, opening.top + 0.25)
    bottom = 0.03 if opening.bottom < 1.2 or not sheer else opening.bottom - 0.1
    bottom = 0.03
    reach = 0.22
    panel = max(0.32, opening.width * open_share)
    out = 0.1
    rod_lo, rod_hi = face.box(opening.start - reach, opening.end + reach, top + 0.02, top + 0.05,
                              out + 0.04)  # fmt: skip
    scene.box(rod_lo, rod_hi, (70, 62, 56), edges=False)
    for s0, s1 in (
        (opening.start - reach + 0.04, opening.start - reach + 0.04 + panel),
        (opening.end + reach - 0.04 - panel, opening.end + reach - 0.04),
    ):
        lo, hi = face.box(s0, s1, bottom, top, out)

        def paint(p: Painter, s0: float = s0, s1: float = s1) -> None:
            _curtain_panel(p, face, s0, s1, bottom, top, out, colour)

        scene.add(lo, hi, paint)


def _curtain_panel(
    p: Painter, face: Wall, s0: float, s1: float, y0: float, y1: float, out: float, colour: RGB
) -> None:
    folds = max(4, round((s1 - s0) / 0.09))
    base = p.lit(colour, face.normal)
    for i in range(folds):
        a = s0 + (s1 - s0) * i / folds
        b = s0 + (s1 - s0) * (i + 1) / folds
        quad = [p.camera.project(c) for c in face.rect(a, b, y0, y1, -out)]
        left, right = quad[0], quad[1]
        mid_y = (quad[0][1] + quad[3][1]) / 2
        p.canvas.gradient(
            quad,
            (left[0], mid_y),
            (right[0], mid_y),
            [(0, shade(base, 0.86)), (0.45, shade(base, 1.05)), (1, shade(base, 0.9))],
        )
    # The hem.
    p.poly(face.rect(s0, s1, y0, y0 + 0.04, -out - 0.005), shade(base, 0.85))


def draw_door(
    p: Painter, room: Room, opening: Opening, colour: RGB, frame: RGB, *, handle: RGB
) -> None:
    """A closed flush door in its frame."""
    face = Wall(room, opening.wall)
    s0, s1, top = opening.start, opening.end, opening.top
    lo, hi = face.box(s0 - 0.07, s1 + 0.07, 0, top + 0.07, 0.02)
    p.box(lo, hi, frame)
    p.poly(face.rect(s0, s1, 0.0, top, -0.021), p.lit(colour, face.normal))
    groove = shade(p.lit(colour, face.normal), 0.9)
    for y in (top * 0.35, top * 0.7):
        p.poly(face.rect(s0 + 0.08, s1 - 0.08, y - 0.006, y + 0.006, -0.022), groove)
    s = s1 - 0.1 if face.name != "right" else s0 + 0.1
    lo, hi = face.box(s - 0.06, s + 0.06, 1.02, 1.06, 0.06)
    p.box(lo, hi, handle, edges=False)


def switch_board(
    p: Painter, room: Room, wall: str, s: float, *, y: float = 1.2, wide: float = 0.3
) -> None:
    """A modular switch plate with a row of switches and a socket."""
    face = Wall(room, wall)
    lo, hi = face.box(s - wide / 2, s + wide / 2, y - 0.06, y + 0.06, 0.012)
    p.box(lo, hi, (246, 245, 242), edges=False)
    keys = max(3, round(wide / 0.05))
    for i in range(keys):
        a = s - wide / 2 + 0.02 + (wide - 0.04) * i / keys
        b = a + (wide - 0.04) / keys - 0.008
        p.poly(face.rect(a, b, y - 0.035, y + 0.035, -0.014), (226, 226, 224))
        p.poly(face.rect(a + 0.004, b - 0.004, y + 0.005, y + 0.02, -0.0145), (190, 192, 196))


def wall_art(
    p: Painter, room: Room, wall: str, s0: float, s1: float, y0: float, y1: float,
    *, rng: random.Random, colours: Sequence[RGB], frame: RGB,
) -> None:  # fmt: skip
    """A framed print of soft shapes (sun, hills, arches), drawn here, never copied."""
    face = Wall(room, wall)
    lo, hi = face.box(s0, s1, y0, y1, 0.03)
    p.box(lo, hi, frame, edges=False)
    inner = face.picture(s0 + 0.03, s1 - 0.03, y0 + 0.03, y1 - 0.03, -0.031)
    width = max(60, round(abs(s1 - s0) * 400))
    height = max(60, round(abs(y1 - y0) * 400))
    art = abstract_art(rng, (width, height), colours)
    p.canvas.texture([p.camera.project(c) for c in inner], art)


def abstract_art(rng: random.Random, size: tuple[int, int], colours: Sequence[RGB]) -> Image.Image:
    width, height = size
    paper = (246, 240, 230)
    art = Image.new("RGB", size, paper)
    draw = ImageDraw.Draw(art)
    margin = min(width, height) * 0.12
    style = rng.randrange(3)
    palette = list(colours)
    rng.shuffle(palette)
    if style == 0:  # a sun over hills
        r = min(width, height) * rng.uniform(0.14, 0.2)
        cx, cy = width * rng.uniform(0.35, 0.65), height * 0.38
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=palette[0])
        for i, colour in enumerate(palette[1:3]):
            base = height * (0.62 + 0.12 * i)
            points = [(margin, height - margin)]
            for k in range(9):
                x = margin + (width - 2 * margin) * k / 8
                points.append((x, base - math.sin(k * 0.8 + i * 1.7) * height * 0.06))
            points.append((width - margin, height - margin))
            draw.polygon(points, fill=colour)
    elif style == 1:  # arches
        for i, colour in enumerate(palette[:3]):
            r = (width - 2 * margin) * (0.45 - i * 0.13)
            cx, base = width / 2, height - margin
            draw.rounded_rectangle((cx - r, base - r * 2.2, cx + r, base), radius=r, fill=colour)
    else:  # stacked stones
        y = height - margin
        for colour in palette[:4]:
            rx = (width - 2 * margin) * rng.uniform(0.22, 0.38)
            ry = height * rng.uniform(0.07, 0.11)
            cx = width / 2 + rng.uniform(-0.05, 0.05) * width
            draw.ellipse((cx - rx, y - 2 * ry, cx + rx, y), fill=colour)
            y -= 2 * ry * 0.9
    # A thin margin line, like a mounted print.
    draw.rectangle((margin * 0.5, margin * 0.5, width - margin * 0.5, height - margin * 0.5),
                   outline=shade(paper, 0.9), width=max(1, round(margin * 0.04)))  # fmt: skip
    return art


# --- Ceiling things ----------------------------------------------------------------------------


def ceiling_fan(scene: Scene, room: Room, x: float, z: float, colour: RGB, *, turn: float) -> None:
    """The ceiling fan every Bengaluru room has: a rod, the motor and three blades."""
    h = room.height
    drop = 0.36
    blade_y = h - drop
    hub = (x, blade_y, z)

    def paint(p: Painter) -> None:
        # Rod and canopy.
        p.cylinder((x, h - 0.06, z), 0.065, 0.06, shade(colour, 0.95), steps=32)
        p.cylinder((x, blade_y + 0.06, z), 0.013, h - 0.06 - blade_y - 0.06, shade(colour, 0.8),
                   steps=12)  # fmt: skip
        blades = []
        for k in range(3):
            angle = turn + k * 2 * math.pi / 3
            blades.append((angle, _blade(x, blade_y, z, angle)))
        motor_depth = p.camera.depth(hub)
        behind = [
            b for a, b in blades if p.camera.depth(_blade_mid(x, blade_y, z, a)) > motor_depth
        ]
        front = [b for a, b in blades if b not in behind]
        underside = shade(colour, 0.78)
        for blade in behind:
            p.poly(blade, underside, radius=p.px(0.03, hub))
        p.cylinder((x, blade_y - 0.05, z), 0.115, 0.1, colour, steps=40)
        p.cylinder((x, blade_y - 0.08, z), 0.07, 0.03, shade(colour, 0.85), steps=32)
        for blade in front:
            p.poly(blade, underside, radius=p.px(0.03, hub))

    scene.add((x - 0.68, blade_y - 0.08, z - 0.68), (x + 0.68, h, z + 0.68), paint)


def _blade(x: float, y: float, z: float, angle: float) -> list[Vec3]:
    c, s = math.cos(angle), math.sin(angle)
    points = []
    for r, half in ((0.1, 0.035), (0.2, 0.05), (0.66, 0.058), (0.66, -0.058), (0.2, -0.05),
                    (0.1, -0.035)):  # fmt: skip
        points.append((x + r * c - half * s, y, z + r * s + half * c))
    return points


def _blade_mid(x: float, y: float, z: float, angle: float) -> Vec3:
    return (x + 0.4 * math.cos(angle), y, z + 0.4 * math.sin(angle))


def ceiling_lights(p: Painter, room: Room, spots: Sequence[tuple[float, float]]) -> None:
    """Round LED lights set in the ceiling, with a little glow."""
    h = room.height
    for x, z in spots:
        ring = [p.camera.project((x + 0.09 * math.cos(a), h - 0.002, z + 0.09 * math.sin(a)))
                for a in (2 * math.pi * i / 32 for i in range(32))]  # fmt: skip
        centre = p.camera.project((x, h, z))
        rx = max(abs(px - centre[0]) for px, _ in ring)
        ry = max(abs(py - centre[1]) for _, py in ring)
        p.canvas.soft([], (255, 250, 236), blur=rx * 1.2, opacity=0.35,
                      ellipses=[(centre, rx * 2.4, ry * 2.4)])  # fmt: skip
        p.canvas.polygon(ring, (250, 250, 246))
        p.canvas.outline(ring, (214, 212, 206), max(1.0, rx * 0.08))


def tube_light(p: Painter, room: Room, wall: str, s: float, y: float = 2.35) -> None:
    face = Wall(room, wall)
    lo, hi = face.box(s - 0.6, s + 0.6, y - 0.025, y + 0.025, 0.04)
    p.box(lo, hi, (250, 250, 248), edges=False)
    centre = p.camera.project(face.at(s, y, -0.04))
    corners = [p.camera.project(c) for c in face.rect(s - 0.6, s + 0.6, y, y)]
    rx = abs(corners[1][0] - corners[0][0]) * 0.6
    p.canvas.soft([], (255, 252, 240), blur=rx * 0.25, opacity=0.25,
                  ellipses=[(centre, rx, rx * 0.25)])  # fmt: skip


# --- Small helpers for rooms --------------------------------------------------------------------


def wall_colours(base: RGB, accent: RGB | None, accent_on: str | None) -> dict[str, RGB]:
    colours = dict.fromkeys(WALLS, base)
    if accent is not None and accent_on is not None:
        colours[accent_on] = accent
    return colours


def ac_unit(scene: Scene, room: Room, wall: str, s: float, y: float = 2.3) -> None:
    """A split air-conditioner's indoor unit, high on a wall."""
    face = Wall(room, wall)
    lo, hi = face.box(s - 0.45, s + 0.45, y, y + 0.3, 0.21)
    white = (244, 244, 241)
    scene.box(lo, hi, white, soft=0.03)
    vent_lo, vent_hi = face.box(s - 0.4, s + 0.4, y + 0.02, y + 0.06, 0.215)
    scene.add(vent_lo, vent_hi, lambda p: p.box(vent_lo, vent_hi, (200, 202, 204), edges=False),
              order=1)  # fmt: skip


def mirror_quad(p: Painter, quad3: Sequence[Vec3], *, tint: RGB = (206, 220, 226)) -> None:
    """A mirror: cool and pale, with a soft diagonal shine."""
    flat = p.camera.flat(quad3)
    if len(flat) < 3:
        return
    xs = [x for x, _ in flat]
    ys = [y for _, y in flat]
    p.canvas.gradient(
        flat,
        (min(xs), min(ys)),
        (max(xs), max(ys)),
        [
            (0, lighten(tint, 0.35)),
            (0.45, tint),
            (0.55, lighten(tint, 0.2)),
            (1, darken(tint, 0.1)),
        ],
    )


def tone(colour: RGB, rng: random.Random, spread: float = 0.04) -> RGB:
    return shade(colour, 1 + rng.uniform(-spread, spread))


def hex_colour(value: str) -> RGB:
    return hex_rgb(value)


def soft_points(points: Sequence[Point], radius: float) -> list[Point]:
    return rounded(points, radius)


def clamp01(value: float) -> float:
    return clamp(value)
