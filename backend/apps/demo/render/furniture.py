"""Furniture and fittings, made of boxes and cylinders (scene.py) with a soft shadow under each.

Every function adds things to a Scene; flat things on the floor (rugs, shadows) are painted at
once, before the scene draws its things far to near. Units are metres; see interior.py for the
room's axes.
"""

from __future__ import annotations

import math
import random

from apps.demo.render.canvas import RGB, darken, lighten, mix, shade
from apps.demo.render.interior import Room, Wall
from apps.demo.render.scene import Painter, Scene

WHITE_CERAMIC = (244, 244, 241)
GREENS = ((74, 122, 72), (96, 146, 84), (58, 102, 64), (120, 162, 96))


def shadow(p: Painter, lo, hi, *, opacity: float = 0.28, y: float = 0.0) -> None:
    p.floor_shadow(lo, hi, opacity=opacity, y=y)


# --- Living room -------------------------------------------------------------------------------


def rug(p: Painter, x0: float, z0: float, x1: float, z1: float, colour: RGB, border: RGB) -> None:
    """A flat rug with a border and three soft stripes."""
    y = 0.004
    p.poly([(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)], p.lit(border, (0, 1, 0)))
    b = 0.1
    p.poly(
        [(x0 + b, y, z0 + b), (x1 - b, y, z0 + b), (x1 - b, y, z1 - b), (x0 + b, y, z1 - b)],
        p.lit(colour, (0, 1, 0)),
    )
    for i in (1, 2, 3):
        z = z0 + (z1 - z0) * i / 4
        p.poly(
            [
                (x0 + b, y, z - 0.03),
                (x1 - b, y, z - 0.03),
                (x1 - b, y, z + 0.03),
                (x0 + b, y, z + 0.03),
            ],
            p.lit(shade(colour, 0.9), (0, 1, 0)),
        )


def sofa(
    scene: Scene, x0: float, x1: float, z_back: float, fabric: RGB, cushions: list[RGB], legs: RGB
) -> None:
    """A three-seater against a wall at z_back (its back to the wall)."""
    depth, seat, top, arm = 0.92, 0.44, 0.86, 0.17
    z0 = z_back - depth
    p = scene.painter
    shadow(p, (x0, 0, z0), (x1, 0.8, z_back), opacity=0.34)
    for x in (x0 + 0.06, x1 - 0.1):  # legs
        scene.box((x, 0, z0 + 0.06), (x + 0.04, 0.1, z0 + 0.1), legs, edges=False)
    scene.box((x0, 0.1, z0), (x1, seat - 0.08, z_back), shade(fabric, 0.92), soft=0.03)
    scene.box((x0 + arm, 0.36, z_back - 0.26), (x1 - arm, top, z_back), fabric, soft=0.05)
    scene.box((x0, 0.1, z0), (x0 + arm, 0.64, z_back), fabric, soft=0.05)
    scene.box((x1 - arm, 0.1, z0), (x1, 0.64, z_back), fabric, soft=0.05)
    seats = 3
    span = (x1 - x0 - 2 * arm) / seats
    for i in range(seats):
        a = x0 + arm + i * span
        scene.box(
            (a + 0.01, seat - 0.08, z0 + 0.02),
            (a + span - 0.01, seat + 0.04, z_back - 0.25),
            lighten(fabric, 0.06),
            soft=0.045,
        )
    for i, colour in enumerate(cushions[:3]):  # throw pillows leaning on the back
        a = x0 + arm + 0.08 + i * (x1 - x0 - 2 * arm - 0.16) / max(1, len(cushions[:3]) - 1) - 0.21
        a = min(max(a, x0 + arm + 0.04), x1 - arm - 0.46)
        scene.box(
            (a, seat + 0.02, z_back - 0.36),
            (a + 0.42, seat + 0.4, z_back - 0.24),
            colour,
            soft=0.06,
        )


def armchair(scene: Scene, x: float, z: float, fabric: RGB, legs: RGB) -> None:
    """A small armchair facing the camera, its back away from it."""
    w, d = 0.78, 0.8
    shadow(scene.painter, (x, 0, z), (x + w, 0.8, z + d), opacity=0.3)
    for lx in (x + 0.06, x + w - 0.1):
        scene.box((lx, 0, z + 0.06), (lx + 0.04, 0.12, z + 0.1), legs, edges=False)
    scene.box((x, 0.12, z), (x + w, 0.42, z + d), shade(fabric, 0.94), soft=0.04)
    scene.box((x, 0.12, z + d - 0.2), (x + w, 0.88, z + d), fabric, soft=0.05)
    scene.box((x, 0.12, z), (x + 0.14, 0.6, z + d), fabric, soft=0.04)
    scene.box((x + w - 0.14, 0.12, z), (x + w, 0.6, z + d), fabric, soft=0.04)


def coffee_table(
    scene: Scene,
    cx: float,
    z0: float,
    z1: float,
    wood: RGB,
    legs: RGB,
    rng: random.Random,
    accents: list[RGB],
) -> None:
    w = 1.1
    x0, x1 = cx - w / 2, cx + w / 2
    p = scene.painter
    shadow(p, (x0, 0, z0), (x1, 0.4, z1), opacity=0.24)
    for x in (x0 + 0.05, x1 - 0.09):
        for z in (z0 + 0.05, z1 - 0.09):
            scene.box((x, 0, z), (x + 0.04, 0.38, z + 0.04), legs, edges=False)
    scene.box((x0 + 0.05, 0.12, z0 + 0.05), (x1 - 0.05, 0.14, z1 - 0.05), shade(wood, 0.9))
    scene.box((x0, 0.38, z0), (x1, 0.43, z1), wood)
    # A tray, a vase and a book on top.
    scene.box((cx - 0.38, 0.43, z0 + 0.12), (cx - 0.08, 0.46, z0 + 0.32), accents[0], edges=False)
    scene.cylinder((cx + 0.2, 0.43, (z0 + z1) / 2), 0.06, 0.2, accents[1], top_radius=0.035)
    scene.box((cx - 0.02, 0.43, z1 - 0.22), (cx + 0.12, 0.47, z1 - 0.1), accents[2], edges=False)


def tv_unit(
    scene: Scene, room: Room, wall: str, s0: float, s1: float, wood: RGB, dark: RGB, *, tv: bool
) -> None:
    """A low cabinet along a wall, with a TV above it."""
    face = Wall(room, wall)
    lo, hi = face.box(s0, s1, 0.18, 0.58, 0.42)
    shadow(scene.painter, lo, hi, opacity=0.22)
    scene.box(lo, hi, wood)
    for share in (0.33, 0.66):  # drawer lines
        s = s0 + (s1 - s0) * share
        a, b = face.box(s - 0.004, s + 0.004, 0.2, 0.56, 0.425)
        scene.box(a, b, shade(wood, 0.8), edges=False)
    if tv:
        mid = (s0 + s1) / 2
        a, b = face.box(mid - 0.62, mid + 0.62, 1.0, 1.72, 0.05)
        scene.box(a, b, dark, colours={"top": shade(dark, 1.3)})
        a, b = face.box(mid - 0.58, mid + 0.58, 1.04, 1.68, 0.052)
        scene.box(a, b, (52, 60, 72), edges=False)


def plant(
    scene: Scene, x: float, z: float, *, pot: RGB, rng: random.Random, tall: float = 1.1
) -> None:
    """A potted plant: a pot and layered leaves (soft blobs, lit from the light's side)."""
    r = 0.17 if tall > 0.8 else 0.12
    p = scene.painter
    shadow(p, (x - r, 0, z - r), (x + r, tall, z + r), opacity=0.26)
    scene.cylinder((x, 0, z), r * 0.85, r * 2.1, pot, top_radius=r, rim=shade(pot, 0.75))
    leaves_seed = rng.random()

    def paint(painter: Painter) -> None:
        local = random.Random(leaves_seed)  # noqa: S311 - drawing, not security
        base_y = r * 2.1
        for i in range(26):
            angle = local.uniform(0, math.tau)
            lift = local.uniform(0.15, 1.0)
            reach = local.uniform(0.05, r * 1.9) * (1.2 - lift * 0.5)
            centre = (
                x + math.cos(angle) * reach,
                base_y + lift * (tall - base_y),
                z + math.sin(angle) * reach * 0.6,
            )
            cx, cy = painter.camera.project(centre)
            size = painter.px(local.uniform(0.07, 0.13), centre)
            colour = GREENS[i % len(GREENS)]
            if math.cos(angle) * (1 if painter.light.direction[0] < 0 else -1) > 0:
                colour = lighten(colour, 0.12)
            painter.canvas.ellipse((cx, cy), size, size * 0.62, colour)

    scene.add((x - r * 2, 0, z - r * 2), (x + r * 2, tall, z + r * 2), paint)


def floor_lamp(scene: Scene, x: float, z: float, metal: RGB, shade_colour: RGB) -> None:
    scene.cylinder((x, 0, z), 0.15, 0.03, metal)
    scene.cylinder((x, 0.03, z), 0.015, 1.35, metal)
    scene.cylinder((x, 1.3, z), 0.21, 0.3, shade_colour, top_radius=0.14)


def side_table(scene: Scene, x: float, z: float, wood: RGB, *, lamp: RGB | None) -> None:
    w = 0.45
    shadow(scene.painter, (x, 0, z), (x + w, 0.55, z + 0.4), opacity=0.22)
    scene.box((x, 0, z), (x + w, 0.55, z + 0.4), wood)
    scene.box(
        (x + 0.03, 0.3, z - 0.002), (x + w - 0.03, 0.302, z + 0.01), shade(wood, 0.8), edges=False
    )
    if lamp is not None:
        cx, cz = x + w / 2, z + 0.2
        scene.cylinder((cx, 0.55, cz), 0.07, 0.2, (226, 220, 210))
        scene.cylinder((cx, 0.75, cz), 0.17, 0.22, lamp, top_radius=0.12)


# --- Bedroom ------------------------------------------------------------------------------------


def bed(
    scene: Scene,
    cx: float,
    z_back: float,
    frame: RGB,
    bedding: RGB,
    pillows: list[RGB],
    throw: RGB,
    *,
    width: float = 1.6,
) -> None:
    """A queen bed, its headboard on the wall at z_back."""
    length = 2.05
    x0, x1, z0 = cx - width / 2, cx + width / 2, z_back - length
    p = scene.painter
    shadow(p, (x0, 0, z0), (x1, 0.7, z_back), opacity=0.32)
    scene.box((x0 - 0.04, 0.0, z_back - 0.07), (x1 + 0.04, 1.18, z_back - 0.01), frame, soft=0.02)
    scene.box((x0 - 0.04, 0.0, z0), (x1 + 0.04, 0.36, z_back - 0.07), frame)
    scene.box((x0, 0.36, z0 + 0.02), (x1, 0.58, z_back - 0.08), (246, 244, 240), soft=0.04)
    scene.box((x0 - 0.02, 0.5, z0), (x1 + 0.02, 0.64, z_back - 0.62), bedding, soft=0.05)
    scene.box((x0 - 0.025, 0.42, z0 + 0.25), (x1 + 0.025, 0.645, z0 + 0.6), throw, soft=0.03)
    for i, colour in enumerate(pillows[:2]):
        a = x0 + 0.08 + i * (width / 2)
        scene.box(
            (a, 0.58, z_back - 0.55), (a + width / 2 - 0.16, 0.78, z_back - 0.15), colour, soft=0.07
        )


def wardrobe(
    scene: Scene, room: Room, wall: str, s0: float, s1: float, colour: RGB, handle: RGB
) -> None:
    """A built-in wardrobe on a side wall: doors with thin lines and long handles."""
    face = Wall(room, wall)
    lo, hi = face.box(s0, s1, 0.0, 2.25, 0.6)
    shadow(scene.painter, lo, hi, opacity=0.2)
    scene.box(lo, hi, colour)
    doors = max(2, round((s1 - s0) / 0.55))
    for i in range(1, doors):
        s = s0 + (s1 - s0) * i / doors
        a, b = face.box(s - 0.004, s + 0.004, 0.08, 2.2, 0.605)
        scene.box(a, b, shade(colour, 0.78), edges=False)
    for i in range(doors):
        s = s0 + (s1 - s0) * (i + (0.82 if i % 2 == 0 else 0.18)) / doors
        a, b = face.box(s - 0.012, s + 0.012, 0.95, 1.35, 0.63)
        scene.box(a, b, handle, edges=False)
    a, b = face.box(s0, s1, 0.0, 0.08, 0.58)
    scene.box(a, b, shade(colour, 0.7), edges=False)


def study_desk(
    scene: Scene, room: Room, wall: str, s0: float, wood: RGB, legs: RGB, chair: RGB
) -> None:
    face = Wall(room, wall)
    lo, hi = face.box(s0, s0 + 1.1, 0.72, 0.76, 0.55)
    shadow(scene.painter, face.at(s0, 0, 0), face.at(s0 + 1.1, 0.76, -0.55), opacity=0.18)
    scene.box(lo, hi, wood)
    for s in (s0 + 0.03, s0 + 1.03):
        a, b = face.box(s, s + 0.04, 0, 0.72, 0.53)
        scene.box(a, b, legs, edges=False)
    a, b = face.box(s0 + 0.35, s0 + 0.75, 0.76, 1.05, 0.2)
    scene.box(a, b, (46, 50, 58))


# --- Kitchen ------------------------------------------------------------------------------------


def counter_run(
    scene: Scene,
    room: Room,
    wall: str,
    s0: float,
    s1: float,
    *,
    cabinet: RGB,
    top: RGB,
    plinth: RGB,
    handle: RGB,
    doors: bool,
) -> None:
    """Base cabinets (or a plain platform) along a wall with a granite top."""
    face = Wall(room, wall)
    lo, hi = face.box(s0, s1, 0.1, 0.86, 0.6)
    shadow(scene.painter, lo, hi, opacity=0.18)
    a, b = face.box(s0, s1, 0.0, 0.1, 0.55)
    scene.box(a, b, plinth, edges=False)
    scene.box(lo, hi, cabinet if doors else (214, 208, 198))
    if doors:
        count = max(2, round((s1 - s0) / 0.5))
        for i in range(1, count):
            s = s0 + (s1 - s0) * i / count
            a, b = face.box(s - 0.004, s + 0.004, 0.12, 0.84, 0.605)
            scene.box(a, b, shade(cabinet, 0.8), edges=False)
        for i in range(count):
            s = s0 + (s1 - s0) * (i + 0.5) / count
            a, b = face.box(s - 0.09, s + 0.09, 0.76, 0.785, 0.62)
            scene.box(a, b, handle, edges=False)
    a, b = face.box(s0, s1, 0.86, 0.9, 0.62)
    scene.box(a, b, top, colours={"top": lighten(top, 0.08)})


def wall_cabinets(
    scene: Scene, room: Room, wall: str, s0: float, s1: float, colour: RGB, handle: RGB
) -> None:
    face = Wall(room, wall)
    lo, hi = face.box(s0, s1, 1.52, 2.2, 0.34)
    scene.box(lo, hi, colour)
    count = max(2, round((s1 - s0) / 0.5))
    for i in range(1, count):
        s = s0 + (s1 - s0) * i / count
        a, b = face.box(s - 0.004, s + 0.004, 1.54, 2.18, 0.345)
        scene.box(a, b, shade(colour, 0.8), edges=False)
    for i in range(count):
        s = s0 + (s1 - s0) * (i + 0.5) / count
        a, b = face.box(s - 0.08, s + 0.08, 1.56, 1.585, 0.36)
        scene.box(a, b, handle, edges=False)


def sink(scene: Scene, room: Room, wall: str, s: float, steel: RGB) -> None:
    face = Wall(room, wall)
    y = 0.902
    quad = [
        face.at(s - 0.38, y, -0.12),
        face.at(s + 0.38, y, -0.12),
        face.at(s + 0.38, y, -0.52),
        face.at(s - 0.38, y, -0.52),
    ]
    lo = (min(q[0] for q in quad), y, min(q[2] for q in quad))
    hi = (max(q[0] for q in quad), y + 0.001, max(q[2] for q in quad))

    def paint(painter: Painter) -> None:
        painter.poly(quad, shade(steel, 0.86))
        inner = [
            face.at(s - 0.33, y, -0.16),
            face.at(s + 0.33, y, -0.16),
            face.at(s + 0.33, y, -0.48),
            face.at(s - 0.33, y, -0.48),
        ]
        painter.poly(inner, shade(steel, 0.66))

    scene.add(lo, hi, paint, order=-1)
    base = face.at(s, 0.9, -0.08)
    scene.cylinder(base, 0.025, 0.3, steel)
    end = face.at(s, 1.18, -0.22)
    a = (min(base[0], end[0]) - 0.015, 1.17, min(base[2], end[2]) - 0.015)
    b = (max(base[0], end[0]) + 0.015, 1.2, max(base[2], end[2]) + 0.015)
    scene.box(a, b, steel, edges=False)


def hob(scene: Scene, room: Room, wall: str, s: float, dark: RGB) -> None:
    face = Wall(room, wall)
    lo, hi = face.box(s - 0.38, s + 0.38, 0.9, 0.93, 0.52)
    scene.box(lo, hi, dark, colours={"top": (30, 31, 34)})
    centre_y = 0.931

    def paint(painter: Painter) -> None:
        for ds, dz in ((-0.2, -0.22), (0.2, -0.22), (0.0, -0.4)):
            centre = face.at(s + ds, centre_y, dz)
            cx, cy = painter.camera.project(centre)
            r = painter.px(0.075, centre)
            ry = r * abs(
                math.sin(
                    math.atan2(
                        painter.camera.position[1] - centre_y,
                        max(0.3, painter.camera.depth(centre)),
                    )
                )
            )
            painter.canvas.ellipse((cx, cy), r, max(1.0, ry), (72, 70, 68))
            painter.canvas.ellipse((cx, cy), r * 0.55, max(1.0, ry * 0.55), (40, 38, 38))

    scene.add(lo, (hi[0], hi[1] + 0.01, hi[2]), paint, order=1)


def chimney(scene: Scene, room: Room, wall: str, s: float, steel: RGB) -> None:
    face = Wall(room, wall)
    lo, hi = face.box(s - 0.4, s + 0.4, 1.6, 1.72, 0.5)
    scene.box(lo, hi, steel)
    a, b = face.box(s - 0.14, s + 0.14, 1.72, 2.3, 0.3)
    scene.box(a, b, shade(steel, 0.95))


def fridge(scene: Scene, x0: float, z0: float, colour: RGB, handle: RGB) -> None:
    w, d, h = 0.7, 0.68, 1.78
    shadow(scene.painter, (x0, 0, z0), (x0 + w, h, z0 + d), opacity=0.25)
    scene.box((x0, 0.02, z0), (x0 + w, h, z0 + d), colour, soft=0.02)
    scene.box(
        (x0 + 0.02, 1.15, z0 - 0.004),
        (x0 + w - 0.02, 1.155, z0 + 0.01),
        shade(colour, 0.75),
        edges=False,
    )
    scene.box((x0 + 0.08, 0.6, z0 - 0.03), (x0 + 0.1, 1.05, z0), handle, edges=False)
    scene.box((x0 + 0.08, 1.25, z0 - 0.03), (x0 + 0.1, 1.55, z0), handle, edges=False)


def dining(scene: Scene, cx: float, cz: float, wood: RGB, seat: RGB, legs: RGB) -> None:
    """A four-seat dining table with chairs."""
    w, d = 1.2, 0.8
    x0, x1, z0, z1 = cx - w / 2, cx + w / 2, cz - d / 2, cz + d / 2
    shadow(scene.painter, (x0 - 0.3, 0, z0 - 0.3), (x1 + 0.3, 0.75, z1 + 0.3), opacity=0.2)
    for x in (x0 - 0.5, x1 + 0.08):
        for z in (cz - 0.32, cz + 0.05):
            scene.box((x, 0, z), (x + 0.42, 0.46, z + 0.36), seat, soft=0.02)
            back = x if x < cx else x + 0.36
            scene.box((back, 0.46, z), (back + 0.06, 0.92, z + 0.36), wood)
    for x in (x0 + 0.04, x1 - 0.08):
        for z in (z0 + 0.04, z1 - 0.08):
            scene.box((x, 0, z), (x + 0.04, 0.72, z + 0.04), legs, edges=False)
    scene.box((x0, 0.72, z0), (x1, 0.76, z1), wood)


# --- Bathroom -----------------------------------------------------------------------------------


def vanity(scene: Scene, room: Room, wall: str, s: float, cabinet: RGB, top: RGB) -> None:
    face = Wall(room, wall)
    lo, hi = face.box(s - 0.4, s + 0.4, 0.25, 0.82, 0.48)
    shadow(scene.painter, lo, hi, opacity=0.18)
    scene.box(lo, hi, cabinet)
    a, b = face.box(s - 0.42, s + 0.42, 0.82, 0.86, 0.5)
    scene.box(a, b, top)
    a, b = face.box(s - 0.24, s + 0.24, 0.86, 0.98, 0.42)
    scene.box(a, b, WHITE_CERAMIC, soft=0.04)
    tap = face.at(s, 0.86, -0.06)
    scene.cylinder(tap, 0.02, 0.2, (196, 200, 204))


def wc(scene: Scene, room: Room, wall: str, s: float) -> None:
    face = Wall(room, wall)
    lo, hi = face.box(s - 0.2, s + 0.2, 0.42, 0.85, 0.2)
    scene.box(lo, hi, WHITE_CERAMIC, soft=0.02)
    centre = face.at(s, 0, -0.45)
    shadow(
        scene.painter,
        (centre[0] - 0.22, 0, centre[2] - 0.22),
        (centre[0] + 0.22, 0.4, centre[2] + 0.22),
        opacity=0.2,
    )
    scene.cylinder(centre, 0.17, 0.4, WHITE_CERAMIC, top_radius=0.2, rim=(214, 214, 212))


def geyser(scene: Scene, room: Room, wall: str, s: float) -> None:
    face = Wall(room, wall)
    lo, hi = face.box(s - 0.22, s + 0.22, 1.85, 2.4, 0.34)
    scene.box(lo, hi, (246, 246, 244), soft=0.03)
    a, b = face.box(s - 0.06, s + 0.06, 2.0, 2.06, 0.35)
    scene.box(a, b, (220, 70, 60), edges=False)


def shower(scene: Scene, room: Room, wall: str, s: float, steel: RGB) -> None:
    face = Wall(room, wall)
    a, b = face.box(s - 0.015, s + 0.015, 1.1, 2.05, 0.03)
    scene.box(a, b, steel, edges=False)
    a, b = face.box(s - 0.015, s + 0.015, 2.02, 2.05, 0.32)
    scene.box(a, b, steel, edges=False)
    head = face.at(s, 1.98, -0.32)
    scene.cylinder(head, 0.1, 0.03, shade(steel, 0.92))
    a, b = face.box(s - 0.06, s + 0.06, 1.1, 1.2, 0.07)
    scene.box(a, b, steel, edges=False)


def glass_panel(p: Painter, x: float, z0: float, z1: float, height: float = 2.0) -> None:
    """A clear glass shower partition: a faint tint and its steel edges."""
    quad = [(x, 0.05, z0), (x, 0.05, z1), (x, height, z1), (x, height, z0)]
    flat = p.camera.flat(quad)
    if len(flat) >= 3:
        p.canvas.overlay(flat, flat[0], flat[2], (210, 232, 236), (0.18, 0.3))
        p.canvas.outline(flat, (176, 184, 190), max(1.0, p.px(0.012, quad[0])))


# --- Balcony and outside ------------------------------------------------------------------------


def railing(
    scene: Scene, x0: float, x1: float, z: float, y0: float, y1: float, colour: RGB
) -> None:
    scene.box((x0, y1 - 0.04, z - 0.03), (x1, y1, z + 0.03), colour, edges=False)
    bars = max(4, round((x1 - x0) / 0.12))
    for i in range(bars + 1):
        x = x0 + (x1 - x0) * i / bars
        scene.box(
            (x - 0.012, y0, z - 0.012), (x + 0.012, y1 - 0.04, z + 0.012), colour, edges=False
        )


def chair(scene: Scene, x: float, z: float, frame: RGB, seat: RGB) -> None:
    shadow(scene.painter, (x, 0, z), (x + 0.5, 0.8, z + 0.5), opacity=0.24)
    for lx in (x, x + 0.46):
        for lz in (z, z + 0.46):
            scene.box((lx, 0, lz), (lx + 0.04, 0.44, lz + 0.04), frame, edges=False)
    scene.box((x, 0.44, z), (x + 0.5, 0.49, z + 0.5), seat, soft=0.02)
    scene.box((x, 0.49, z + 0.44), (x + 0.5, 0.9, z + 0.5), frame)


def drying_stand(
    scene: Scene, x0: float, x1: float, z: float, colour: RGB, clothes: list[RGB]
) -> None:
    for x in (x0, x1):
        scene.box((x - 0.012, 0, z - 0.25), (x + 0.012, 1.0, z - 0.226), colour, edges=False)
        scene.box((x - 0.012, 0, z + 0.226), (x + 0.012, 1.0, z + 0.25), colour, edges=False)
    for dz in (-0.18, 0.0, 0.18):
        scene.box((x0, 0.98, z + dz - 0.008), (x1, 0.995, z + dz + 0.008), colour, edges=False)
    step = (x1 - x0) / (len(clothes) + 1)
    for i, colour_ in enumerate(clothes):
        a = x0 + step * (i + 0.6)
        scene.box((a, 0.62, z - 0.18), (a + step * 0.7, 0.98, z - 0.17), colour_, edges=False)


def tone_of(colour: RGB, amount: float) -> RGB:
    return lighten(colour, amount) if amount > 0 else darken(colour, -amount)


def blend(a: RGB, b: RGB, t: float) -> RGB:
    return mix(a, b, t)
