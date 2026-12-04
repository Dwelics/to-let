"""A tiny 3D scene: a pinhole camera (it may turn a little left or right, so rooms show in one- or
two-point perspective, verticals always straight), sunlight from one direction, and things made
of boxes, cylinders and flat shapes, drawn far to near.

Units: metres. x = right, y = up, z = away from where the camera stands (into the room).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from apps.demo.render.canvas import RGB, Canvas, Point, hull, mix, rounded, shade

Vec3 = tuple[float, float, float]

FACE_NORMALS: dict[str, Vec3] = {
    "front": (0, 0, -1),
    "back": (0, 0, 1),
    "left": (-1, 0, 0),
    "right": (1, 0, 0),
    "top": (0, 1, 0),
    "bottom": (0, -1, 0),
}


def normalised(v: Vec3) -> Vec3:
    length = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) or 1.0
    return v[0] / length, v[1] / length, v[2] / length


def dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


@dataclass(frozen=True)
class Camera:
    position: Vec3
    focal: float  # canvas pixels
    centre: Point  # the principal point: the horizon and the main vanishing point pass here
    yaw: float = 0.0  # radians; > 0 turns the view to the right
    near: float = 0.2  # metres; nearer parts of a shape are cut off

    @classmethod
    def for_canvas(
        cls,
        size: tuple[int, int],
        position: Vec3,
        *,
        fov_degrees: float,
        yaw_degrees: float = 0.0,
        horizon: float = 0.5,
        shift: float = 0.0,
    ) -> Camera:
        """`fov_degrees` = horizontal field of view; `horizon` = where the eye level sits, as a
        share of the height from the top; `shift` moves the picture sideways (share of width)."""
        width, height = size
        focal = (width / 2) / math.tan(math.radians(fov_degrees) / 2)
        return cls(
            position=position,
            focal=focal,
            centre=(width * (0.5 + shift), height * horizon),
            yaw=math.radians(yaw_degrees),
        )

    def view(self, p: Vec3) -> Vec3:
        dx, dy, dz = p[0] - self.position[0], p[1] - self.position[1], p[2] - self.position[2]
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return c * dx - s * dz, dy, s * dx + c * dz

    def project(self, p: Vec3) -> Point:
        x, y, z = self.view(p)
        z = max(z, 1e-6)
        return self.centre[0] + self.focal * x / z, self.centre[1] - self.focal * y / z

    def flat(self, polygon: Sequence[Vec3]) -> list[Point]:
        """The polygon on the canvas, with any part behind the near plane cut off."""
        viewed = [self.view(p) for p in polygon]
        clipped = _clip_near(viewed, self.near)
        return [
            (self.centre[0] + self.focal * x / z, self.centre[1] - self.focal * y / z)
            for x, y, z in clipped
        ]

    def scale(self, p: Vec3) -> float:
        """Canvas pixels per metre at this point."""
        return self.focal / max(self.view(p)[2], self.near)

    def depth(self, p: Vec3) -> float:
        return self.view(p)[2]


def _clip_near(points: list[Vec3], near: float) -> list[Vec3]:
    if all(p[2] >= near for p in points):
        return points
    result: list[Vec3] = []
    count = len(points)
    for index in range(count):
        a, b = points[index], points[(index + 1) % count]
        a_in, b_in = a[2] >= near, b[2] >= near
        if a_in:
            result.append(a)
        if a_in != b_in:
            t = (near - a[2]) / (b[2] - a[2])
            result.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, near))
    return result


@dataclass(frozen=True)
class Light:
    """Daylight from a window (or the sky outdoors) plus soft light from everywhere else."""

    direction: Vec3  # where the light travels, e.g. (1, -0.7, 0.2) from a window on the left
    ambient: float = 0.74
    sky: float = 0.16  # extra for faces looking up
    sun: float = 0.24  # extra for faces turned toward the light
    fill: float = 0.12  # extra for faces turned toward the camera (light bouncing back)

    def factor(self, normal: Vec3) -> float:
        light = normalised(self.direction)
        toward_sun = max(0.0, -dot(normal, light))
        return (
            self.ambient
            + self.sky * max(0.0, normal[1])
            + self.sun * toward_sun
            + self.fill * max(0.0, -normal[2])
            - 0.1 * max(0.0, -normal[1])
        )


@dataclass
class Painter:
    canvas: Canvas
    camera: Camera
    light: Light
    edges: bool = True  # thin darker edges on boxes (the clean illustration look)

    def px(self, metres: float, at: Vec3) -> float:
        return metres * self.camera.scale(at)

    def lit(self, colour: RGB, normal: Vec3) -> RGB:
        return shade(colour, self.light.factor(normal))

    def poly(self, points: Sequence[Vec3], colour: RGB, *, radius: float = 0) -> list[Point]:
        flat = self.camera.flat(points)
        self.canvas.polygon(flat, colour, radius=radius)
        return flat

    def visible(self, normal: Vec3, on_face: Vec3) -> bool:
        cam = self.camera.position
        to_camera = (cam[0] - on_face[0], cam[1] - on_face[1], cam[2] - on_face[2])
        return dot(normal, to_camera) > 1e-9

    def box(
        self,
        lo: Vec3,
        hi: Vec3,
        colour: RGB,
        *,
        colours: dict[str, RGB] | None = None,
        soft: float = 0,
        edges: bool | None = None,
        skip: Sequence[str] = (),
    ) -> None:
        """An axis-aligned box: its visible faces, shaded by the light. `colours` overrides the
        colour of single faces ("top", "front"...); `soft` rounds its corners (in metres)."""
        faces = []
        for name, quad in box_faces(lo, hi).items():
            if name in skip:
                continue
            normal = FACE_NORMALS[name]
            if not self.visible(normal, quad[0]):
                continue
            base = (colours or {}).get(name, colour)
            faces.append((name, self.camera.flat(quad), self.lit(base, normal)))
        if not faces:
            return
        centre = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)
        radius = self.px(soft, centre) if soft else 0
        if radius:
            # Soft things (cushions, mattresses): the outline first, then rounded faces.
            outline = hull([p for _, flat, _ in faces for p in flat])
            darkest = min((c for _, _, c in faces), key=sum)
            self.canvas.polygon(outline, darkest, radius=radius)
            for _, flat, face_colour in faces:
                self.canvas.polygon(flat, face_colour, radius=radius * 0.7)
            return
        for _, flat, face_colour in faces:
            self.canvas.polygon(flat, face_colour)
        if edges if edges is not None else self.edges:
            width = max(1.0, self.px(0.006, centre))
            for _, flat, face_colour in faces:
                self.canvas.outline(flat, shade(face_colour, 0.9), width)

    def cylinder(
        self,
        base: Vec3,
        radius: float,
        height: float,
        colour: RGB,
        *,
        top_radius: float | None = None,
        top_colour: RGB | None = None,
        steps: int = 40,
        rim: RGB | None = None,
    ) -> None:
        """An upright cylinder or cone part (pots, lamps, tanks, legs), round-shaded."""
        top_radius = radius if top_radius is None else top_radius
        x, y, z = base
        bottom = [
            self.camera.project((x + radius * math.cos(a), y, z + radius * math.sin(a)))
            for a in _angles(steps)
        ]
        top = [
            self.camera.project(
                (x + top_radius * math.cos(a), y + height, z + top_radius * math.sin(a))
            )
            for a in _angles(steps)
        ]
        outline = hull(bottom + top)
        if len(outline) < 3:
            return
        xs = [p[0] for p in outline]
        left, right = min(xs), max(xs)
        mid_y = sum(p[1] for p in outline) / len(outline)
        lit_side = shade(colour, 1.06)
        dark_side = shade(colour, 0.72)
        light_from_left = self.light.direction[0] > 0
        start, end = ((left, mid_y), (right, mid_y))
        stops = (
            [(0.0, shade(colour, 0.9)), (0.3, lit_side), (1.0, dark_side)]
            if light_from_left
            else [(0.0, dark_side), (0.7, lit_side), (1.0, shade(colour, 0.9))]
        )
        self.canvas.gradient(outline, start, end, stops)
        eye = self.camera.position[1]
        if eye > y + height:
            self.canvas.polygon(top, top_colour or shade(colour, 1.08))
            if rim is not None:
                self.canvas.outline(top, rim, max(1.0, self.px(0.008, base)))
        elif eye < y:
            self.canvas.polygon(bottom, top_colour or shade(colour, 0.8))

    def floor_shadow(
        self,
        lo: Vec3,
        hi: Vec3,
        *,
        y: float = 0.0,
        opacity: float = 0.3,
        spread: float = 0.06,
        cast: float = 0.25,
    ) -> None:
        """A soft shadow on the floor (or on a surface at height y) under a thing standing on it:
        a dark core at its foot and a lighter one thrown away from the light."""
        x0, _, z0 = lo
        x1, _, z1 = hi
        foot = [(x0 - spread, y, z0 - spread), (x1 + spread, y, z0 - spread),
                (x1 + spread, y, z1 + spread), (x0 - spread, y, z1 + spread)]  # fmt: skip
        flat = self.camera.flat(foot)
        if len(flat) < 3:
            return
        centre = ((x0 + x1) / 2, y, (z0 + z1) / 2)
        blur = max(2.0, self.px(0.07, centre))
        self.canvas.soft([flat], (40, 32, 26), blur=blur, opacity=opacity)
        if cast > 0:
            dx, dy, dz = normalised(self.light.direction)
            height = hi[1] - y
            reach = cast * height / max(0.3, -dy)
            ox, oz = dx * reach, dz * reach
            thrown = [(px + ox, py, pz + oz) for px, py, pz in foot]
            flat_thrown = self.camera.flat(thrown)
            both = hull(flat + flat_thrown)
            self.canvas.soft([both], (40, 32, 26), blur=blur * 2.2, opacity=opacity * 0.45)

    def soft_rect(
        self, corners: Sequence[Vec3], colour: RGB, *, blur_m: float, opacity: float
    ) -> None:
        flat = self.camera.flat(corners)
        if len(flat) >= 3:
            centre = tuple(sum(c[i] for c in corners) / len(corners) for i in range(3))
            blur = max(1.5, self.px(blur_m, centre))  # type: ignore[arg-type]
            self.canvas.soft([flat], colour, blur=blur, opacity=opacity)

    def rounded_flat(self, corners: Sequence[Vec3], colour: RGB, radius_m: float) -> None:
        flat = self.camera.flat(corners)
        if len(flat) >= 3:
            centre = tuple(sum(c[i] for c in corners) / len(corners) for i in range(3))
            self.canvas.polygon(rounded(flat, self.px(radius_m, centre)), colour)  # type: ignore[arg-type]


def box_faces(lo: Vec3, hi: Vec3) -> dict[str, list[Vec3]]:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    return {
        "back": [(x1, y0, z1), (x0, y0, z1), (x0, y1, z1), (x1, y1, z1)],
        "left": [(x0, y0, z1), (x0, y0, z0), (x0, y1, z0), (x0, y1, z1)],
        "right": [(x1, y0, z0), (x1, y0, z1), (x1, y1, z1), (x1, y1, z0)],
        "bottom": [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)],
        "top": [(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)],
        "front": [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)],
    }


def _angles(steps: int) -> list[float]:
    return [2 * math.pi * i / steps for i in range(steps)]


# --- Things and the order they are drawn in ----------------------------------------------------


@dataclass
class Thing:
    lo: Vec3
    hi: Vec3
    paint: Callable[[Painter], None]
    order: int = 0  # among things in the same spot: lower first


@dataclass
class Scene:
    """Collects things, then draws them so nearer ones cover farther ones (painter's order from
    the boxes around them: of two boxes apart along some axis, the one on the far side from the
    camera goes first)."""

    painter: Painter
    things: list[Thing] = field(default_factory=list)

    def add(self, lo: Vec3, hi: Vec3, paint: Callable[[Painter], None], *, order: int = 0) -> None:
        self.things.append(Thing(_lo(lo, hi), _hi(lo, hi), paint, order))

    def box(self, lo: Vec3, hi: Vec3, colour: RGB, **options) -> None:
        low, high = _lo(lo, hi), _hi(lo, hi)
        self.add(low, high, lambda p: p.box(low, high, colour, **options))

    def cylinder(self, base: Vec3, radius: float, height: float, colour: RGB, **options) -> None:
        r = max(radius, options.get("top_radius") or 0)
        lo = (base[0] - r, base[1], base[2] - r)
        hi = (base[0] + r, base[1] + height, base[2] + r)
        self.add(lo, hi, lambda p: p.cylinder(base, radius, height, colour, **options))

    def draw(self) -> None:
        for thing in _painter_order(self.things, self.painter.camera):
            thing.paint(self.painter)
        self.things.clear()


def _lo(a: Vec3, b: Vec3) -> Vec3:
    return min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2])


def _hi(a: Vec3, b: Vec3) -> Vec3:
    return max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2])


def _painter_order(things: list[Thing], camera: Camera) -> list[Thing]:
    cam = camera.position
    count = len(things)
    boxes = [_screen_box(t, camera) for t in things]
    after: list[set[int]] = [set() for _ in range(count)]  # i -> things drawn after i
    waiting = [0] * count
    for i in range(count):
        for j in range(i + 1, count):
            if not _overlap(boxes[i], boxes[j]):
                continue
            first = _first(things[i], things[j], cam)
            if first is None:
                continue
            a, b = (i, j) if first == 0 else (j, i)
            if b not in after[a]:
                after[a].add(b)
                waiting[b] += 1

    def distance(index: int) -> float:
        t = things[index]
        centre = [(t.lo[k] + t.hi[k]) / 2 for k in range(3)]
        return math.dist(centre, cam)

    result: list[Thing] = []
    ready = [i for i in range(count) if waiting[i] == 0]
    done = [False] * count
    while len(result) < count:
        if not ready:
            # A cycle (rare): take the farthest thing that is left.
            ready = [max((i for i in range(count) if not done[i]), key=distance)]
        # Farthest first among those free to go; ties keep the order they were added in.
        ready.sort(key=lambda i: (-distance(i), things[i].order, i))
        index = ready.pop(0)
        if done[index]:
            continue
        done[index] = True
        result.append(things[index])
        for other in after[index]:
            waiting[other] -= 1
            if waiting[other] == 0 and not done[other]:
                ready.append(other)
    return result


def _first(a: Thing, b: Thing, cam: Vec3) -> int | None:
    """0 if `a` must be drawn before `b`, 1 if after, None if either order is fine."""
    for axis in range(3):
        if a.hi[axis] <= b.lo[axis] + 1e-9:  # a is on the low side of b along this axis
            if cam[axis] >= b.lo[axis]:
                return 0  # the camera is on b's side: a is behind
            if cam[axis] <= a.hi[axis]:
                return 1
            return None  # the camera is in the gap: they cannot cover each other
        if b.hi[axis] <= a.lo[axis] + 1e-9:
            if cam[axis] >= a.lo[axis]:
                return 1
            if cam[axis] <= b.hi[axis]:
                return 0
            return None
    # Overlapping boxes: the explicit order, then the farther one first.
    if a.order != b.order:
        return 0 if a.order < b.order else 1
    da = math.dist([(a.lo[k] + a.hi[k]) / 2 for k in range(3)], cam)
    db = math.dist([(b.lo[k] + b.hi[k]) / 2 for k in range(3)], cam)
    return 0 if da >= db else 1


def _screen_box(thing: Thing, camera: Camera) -> tuple[float, float, float, float]:
    corners = [
        (x, y, z)
        for x in (thing.lo[0], thing.hi[0])
        for y in (thing.lo[1], thing.hi[1])
        for z in (thing.lo[2], thing.hi[2])
    ]
    viewed = [camera.view(c) for c in corners]
    if all(v[2] <= camera.near for v in viewed):
        return (0.0, 0.0, -1.0, -1.0)  # behind the camera: overlaps nothing
    points = [
        camera.project(c) if v[2] > camera.near else None
        for c, v in zip(corners, viewed, strict=True)
    ]
    shown = [p for p in points if p is not None]
    if len(shown) < len(points):
        return (-1e9, -1e9, 1e9, 1e9)  # partly behind: assume it may cover anything
    xs = [p[0] for p in shown]
    ys = [p[1] for p in shown]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def blend(a: RGB, b: RGB, t: float) -> RGB:
    return mix(a, b, t)
